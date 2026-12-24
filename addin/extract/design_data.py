"""What belongs to a design besides its shape: the part number, description, and materials, the
construction geometry, the timeline groups, the units, the named views, and the selection sets.

Nothing here may stop an export or change a shape. A property that this Fusion doesn't have is left
out silently. One that Fusion refuses to give is left out with a note.
"""

import math
import re

from . import geometry, units
from .common import component_key, is_direct, items, native, no_shape_notes, token, type_name


def read(obj, name, label=None, warn=None):
    """A property, or None when it isn't there or Fusion refuses it. `label` and `warn` name a refusal."""
    try:
        return getattr(obj, name, None)
    except Exception as exc:
        if warn is not None:
            warn(f"Info: {label}: Fusion couldn't give it: {exc}; left out")
        return None


def text(value):
    """A text that a person typed, without what SolidCraft doesn't take, or ""."""
    if not isinstance(value, str):
        return ""
    return "".join(c for c in value if c in "\n\t" or ord(c) >= 32 and ord(c) != 127).strip()


def listed(names, most=20):
    """The names in one sentence, cut off after the first `most`."""
    shown = ", ".join(names[:most])
    return shown + (f", and {len(names) - most} more" if len(names) > most else "")


def _finite(values):
    return all(math.isfinite(v) for v in values)


# --- Part number, description, and material ---------------------------------------------------

MAX_TEXT = 4096  # bytes in one text property of a SolidCraft design or component


def properties(component, warn):
    """The part number and the description of a component. Fusion fills the part number in with the
    component's name, which says nothing more, so that one is left out."""
    label = str(read(component, "name") or "Component")
    found = {}
    number = text(read(component, "partNumber", f"{label}: part number", warn))
    # The name of the top component ends with the version of the saved file.
    if number and number not in (label, re.sub(r" v\d+$", "", label)):
        found["part_number"] = number
    description = text(read(component, "description", f"{label}: description", warn))
    if description:
        found["description"] = description
    for key, value in list(found.items()):
        if len(value.encode("utf-8")) > MAX_TEXT:
            warn(f"Info: {label}: its {key.replace('_', ' ')} is longer than {MAX_TEXT} bytes; left out")
            del found[key]
    return found


def _density(body, props):
    """The density in g/cm3, or None. Fusion states a mass in kg for a volume in cm3, and a density
    beside them. Where they disagree the unit of one isn't what it is taken for, so neither counts."""
    for source in (props, read(body, "physicalProperties")):
        mass, volume, stated = (read(source, name) for name in ("mass", "volume", "density"))
        try:
            found = [1000 * float(stated)] if stated is not None else []
            if mass is not None and volume and float(volume) > 0:
                found.append(1000 * float(mass) / float(volume))
        except (TypeError, ValueError):
            return None
        if found:
            low, high = min(found), max(found)
            if _finite(found) and 0 < low <= high <= 1000 and high - low <= 1e-3 * high:
                return float(f"{found[0]:.6g}")
            return None
    return None


def material(body, props, ctx):
    """The physical material of a body as {name, density_g_cm3}, or None. SolidCraft has no material
    without a density."""
    label = str(read(body, "name") or "body")
    try:
        name = text(getattr(getattr(body, "material", None), "name", None))
    except Exception:
        ctx.no_material.append(label)
        return None
    if not name:
        return None
    density = _density(body, props)
    if density is None:
        ctx.no_material.append(f"{label} ({name})")
        return None
    return {"name": name[:100].strip(), "density_g_cm3": density}


def note_materials(ctx):
    """Name the bodies whose material is left out. It comes after the notes that say why a part keeps
    its finished shape: the first note of a part is taken for the reason."""
    if ctx.no_material:
        ctx.warn("Info: the material of these bodies is left out, because Fusion doesn't give its name and a "
                 f"certain density: {listed(ctx.no_material)}")


def part_properties(design, warn):
    """The properties of the component that a part is read from. A single design is its top component."""
    try:
        component = read(design, "rootComponent")
        if component is None:
            components = items(design.allComponents)
            component = components[0] if len(components) == 1 else None
        return properties(component, warn) if component is not None else {}
    except Exception as exc:
        warn(f"Info: part number and description: {exc}; left out")
        return {}


def note_subassemblies(components, written, notes):
    """Name the subassemblies whose part number or description has no place. SolidCraft gets the parts
    in them, and no component for a subassembly without a body of its own."""
    lost = {}
    for component in components:
        key = component_key(component)
        if key not in written and key not in lost and properties(component, lambda note: None):
            lost[key] = str(component.name)
    if lost:
        notes.append("Info: the part number and the description of these subassemblies are left out, because "
                     f"SolidCraft gets only the parts in them: {listed(list(lost.values()))}")


# --- Parameters -------------------------------------------------------------------------------

def text_parameter(parameter):
    """The text of a text parameter in quotes, as it is written in Fusion, or None. Only one plain
    text: how Fusion writes a quote inside one, and how it joins several, isn't known."""
    stated = str(read(parameter, "expression") or "").strip()
    for quote in ("'", '"'):
        if len(stated) >= 2 and stated[0] == stated[-1] == quote:
            inner = stated[1:-1]
            if not any(c in inner for c in ("'", '"', "\\")) and text(inner) == inner.strip():
                return stated
    return None


def note_parameter(row, parameter):
    """Add a parameter's comment to its row, and whether it is a favorite."""
    comment = text(read(parameter, "comment"))
    if len(comment.encode("utf-8")) > MAX_TEXT:
        comment = comment.encode("utf-8")[:MAX_TEXT - 4].decode("utf-8", "ignore") + " ..."
    if comment:
        row["comment"] = comment
    if row["kind"] == "user" and read(parameter, "isFavorite") is True:
        row["favorite"] = True
    return row


# --- Construction planes, axes, and points ----------------------------------------------------

CONSTRUCTION = {"ConstructionPlane": "plane", "ConstructionAxis": "axis", "ConstructionPoint": "point"}

# The origin planes as SolidCraft has them: the direction its offsets count in. Fusion's XZ plane
# faces the other way.
_ORIGIN_PLANES = {"XY": ([0.0, 0.0, 1.0], "xYConstructionPlane"),
                  "XZ": ([0.0, -1.0, 0.0], "xZConstructionPlane"),
                  "YZ": ([1.0, 0.0, 0.0], "yZConstructionPlane")}


def _place(entity, kind, plane):
    """Where a construction item stands, in mm, or None when Fusion doesn't say."""
    try:
        if kind == "plane":
            return {"plane": {key: list(value) for key, value in plane.items()}}
        shape = entity.geometry
        if kind == "point":
            row = {"point": [units.cm_to_mm(v) for v in (shape.x, shape.y, shape.z)]}
            return row if _finite(row["point"]) else None
        direction = geometry.normalize(units.vector3(shape.direction))
        row = {"origin": [units.cm_to_mm(v) for v in (shape.origin.x, shape.origin.y, shape.origin.z)],
               "direction": direction}
        ok = _finite(row["origin"] + direction) and abs(geometry.dot(direction, direction) - 1) < 1e-6
        return row if ok else None
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return None


def _is_origin_plane(target, name, member):
    """Whether `target` is an origin plane of its component. Its place has to agree as well."""
    try:
        normal = geometry.normalize(units.vector3(target.geometry.normal))
        origin = units.point3_mm(target.geometry.origin)
        if abs(abs(geometry.dot(normal, _ORIGIN_PLANES[name][0])) - 1) > 1e-9 or not geometry.close(origin, [0, 0, 0]):
            return False
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return False
    own = read(read(target, "component"), member)
    return native(own) is target or own is not None and token(own) == token(target) or read(target, "name") == name


def _base(entity, row, ctx):
    """What an offset plane follows, as (name of an origin plane or id of an earlier plane, the
    distance in mm), or None. The distance is measured between the two planes, so it doesn't depend
    on which way Fusion counts it."""
    definition = read(entity, "definition")
    if "Offset" not in type_name(definition):
        return None
    target = native(read(definition, "planarEntity"))
    if type_name(target) != "ConstructionPlane":
        return None
    found = None
    for name, (normal, member) in _ORIGIN_PLANES.items():
        if _is_origin_plane(target, name, member):
            found = name, normal, [0.0, 0.0, 0.0]
    if found is None:
        found = ctx.construction_planes.get(token(target))
    if found is None:
        return None
    base, normal, origin = found
    own = geometry.cross(row["plane"]["x_dir"], row["plane"]["y_dir"])
    if abs(abs(geometry.dot(own, normal)) - 1) > 1e-9:
        return None
    apart = [a - b for a, b in zip(row["plane"]["origin"], origin)]
    return base, geometry.dot(apart, normal), normal


def _made_from(entity):
    """What a construction item was made from, in words, such as "two edges", or ""."""
    kind = re.sub(r"Construction(Plane|Axis|Point)|Definition", "", type_name(read(entity, "definition")))
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", kind).lower()


def note_construction(ctx, entity, name, after, plane=None):
    """Add a construction item to those of the part. `after` is the id of the timeline row it
    follows, or None. `plane` is the frame of a plane that was read already. False when Fusion
    doesn't say where the item stands."""
    try:
        return _note_construction(ctx, entity, name, after, plane)
    except Exception as exc:
        ctx.warn(f"Info: {name}: this construction item could not be read: {exc}; left out")
        return True


def note_axis_or_point(ctx, entry, name, after):
    """`note_construction` for a timeline entry, whose entity is read again: the marker has moved."""
    try:
        entity = native(entry.entity)
    except Exception:
        return False
    return note_construction(ctx, entity, name, after)


def _note_construction(ctx, entity, name, after, plane):
    kind = CONSTRUCTION[type_name(entity)]
    row = _place(entity, kind, plane)
    if row is None:
        return False
    row = {"id": f"k{len(ctx.construction) + 1}", "kind": kind, "name": name, "after": after, **row}
    base = None
    if kind == "plane":
        base = _base(entity, row, ctx)
        normal = geometry.cross(row["plane"]["x_dir"], row["plane"]["y_dir"])
        if base:
            row["base"], row["offset_mm"], normal = base
        ctx.construction_planes[token(entity)] = row["id"], normal, row["plane"]["origin"]
    made_from = "" if base else _made_from(entity)
    if made_from:
        ctx.construction_fixed.append(f"{name} ({made_from})")
    ctx.construction.append(row)
    return True


def note_fixed(ctx):
    """Name the construction items that no longer follow what they were made from."""
    if ctx.construction_fixed:
        ctx.warn("Info: these construction items stand where Fusion shows them, but no longer follow what they were "
                 f"made from: {listed(ctx.construction_fixed)}")


def bodies_off(component):
    """Whether the light bulb of the component's Bodies folder is off, which hides all of them."""
    return read(component, "isBodiesFolderLightBulbOn") is False


def mark_hidden_construction(rows, components):
    """State "visible": false on the construction items that Fusion hides, by their own light bulb or
    that of the Construction folder. Call it with the timeline marker where the user left it."""
    collections = {"plane": "constructionPlanes", "axis": "constructionAxes", "point": "constructionPoints"}
    shown, hidden = set(), set()
    if not rows:
        return
    for component in components:
        folder = read(component, "isConstructionFolderLightBulbOn") is False
        for kind, collection in collections.items():
            try:
                for item in items(read(component, collection)):
                    off = folder or read(item, "isLightBulbOn") is False
                    (hidden if off else shown).add((kind, str(item.name)))
            except (AttributeError, RuntimeError):
                continue
    for row in rows:
        if (row["kind"], row["name"]) in hidden - shown:
            row["visible"] = False


def not_placed(component, entries, why):
    """What to say for construction axes and points that no part can take."""
    where = f"{read(component, 'name')}: " if component is not None else ""
    return (f"Info: {where}these construction axes and points aren't exported, because {why}: "
            f"{listed([str(entry.name) for entry in entries])}")


# --- Timeline groups --------------------------------------------------------------------------

def _members(entries, at):
    """How many entries after the group at `at` belong to it, or None when that isn't certain. Fusion
    lists the steps of a group right after it; the group names them as well, and both have to agree."""
    group = entries[at]
    try:
        count = int(group.count)
        names = [str(group.item(index).name) for index in range(count)]
        found = [str(entry.name) for entry in entries[at + 1:at + 1 + count]]
    except (AttributeError, IndexError, RuntimeError, TypeError, ValueError):
        return None
    return count if names == found else None


def timeline_groups(entries, warn):
    """The timeline group of each entry as {place: {"id", "name"}}. A group inside another one keeps
    its own steps: SolidCraft's script can't put a group into another."""
    found, unsure, outer = {}, [], []
    for at, entry in enumerate(entries):
        if not getattr(entry, "isGroup", False):
            continue
        name = text(str(read(entry, "name") or ""))[:128].strip() or "Group"
        count = _members(entries, at)
        if count is None:
            if read(entry, "count") is not None:
                unsure.append(name)
            continue
        inside = range(at + 1, at + 1 + count)
        if any(getattr(entries[place], "isGroup", False) for place in inside):
            outer.append(name)
        # A group inside this one comes later in the list, so it takes its steps over.
        for place in inside:
            found[place] = {"id": f"g{at + 1}", "name": name}
    if unsure:
        warn(f"Info: these timeline groups aren't exported, because their steps can't be told: {listed(unsure)}")
    if outer:
        warn("Info: these timeline groups hold other groups; SolidCraft gets the inner ones, and the outer one only "
             f"with the steps before or after them: {listed(outer)}")
    return found


class GroupTags:
    """States its timeline group on each row of a part. `groups` is by the id of a timeline entry for
    a part of an assembly, and None for a single design, whose own timeline is asked."""

    def __init__(self, ctx, timeline, rows, groups, marker):
        self.lists, self.done, self.group = (rows, ctx.construction), [0, 0], None
        self.by_entry, self.by_place = groups, {}
        if groups is None:
            entries = [timeline.item(index) for index in range(min(marker, timeline.count))]
            self.by_place = timeline_groups(entries, ctx.warn)

    def at(self, place, entry):
        """The step at `place` is next, so the rows added since the last call are the last step's."""
        self.close()
        if self.by_entry is None:
            self.group = self.by_place.get(place)
        else:
            self.group = self.by_entry.get(id(entry), (None, None))[1]

    def close(self):
        for index, rows in enumerate(self.lists):
            if self.group:
                for row in rows[self.done[index]:]:
                    row["group"] = dict(self.group)
            self.done[index] = len(rows)


# --- What the whole design has ----------------------------------------------------------------

DESIGN_UNITS = ("mm", "cm", "m", "in", "ft")


def design_units(design, warn):
    """The length unit the design shows, or None."""
    manager = read(design, "unitsManager", "the design's units", warn) or read(design, "fusionUnitsManager")
    unit = str(read(manager, "defaultLengthUnits", "the design's units", warn) or "").strip().lower()
    if unit and unit not in DESIGN_UNITS:
        warn(f"Info: the design's unit {unit}: SolidCraft has no such design unit; left out")
        return None
    return unit or None


def _camera(camera):
    """A camera as {eye_mm, target_mm, up, fov_deg}. Without fov_deg the view is a parallel one."""
    row = {"eye_mm": units.point3_mm(camera.eye), "target_mm": units.point3_mm(camera.target),
           "up": units.vector3(camera.upVector)}
    if not all(map(_finite, row.values())) or math.dist(row["eye_mm"], row["target_mm"]) < 1e-6:
        raise ValueError("its eye and its target don't state a direction")
    if int(camera.cameraType) != 0:  # OrthographicCameraType
        angle = units.rad_to_deg(camera.perspectiveAngle)
        if not 0 < angle < 180:
            raise ValueError("its perspective angle isn't one that a view can have")
        row["fov_deg"] = angle
    return row


def named_views(design, warn):
    """The named views that a person saved. Every design has the built-in ones."""
    try:
        found = items(read(design, "namedViews", "the named views", warn))
    except Exception as exc:
        warn(f"Info: the named views: Fusion couldn't list them: {exc}; left out")
        return []
    rows, parallel = [], []
    for view in found:
        name = text(str(read(view, "name") or ""))[:100].strip()
        built_in = read(view, "isBuiltIn")
        if built_in is True or not name or built_in is None and name.lower() in ("home", "top", "front", "right"):
            continue
        try:
            row = {"name": name, **_camera(view.camera)}
        except Exception as exc:
            warn(f"Info: the named view {name} could not be read: {exc}; left out")
            continue
        if "fov_deg" not in row:
            parallel.append(name)
        rows.append(row)
    if parallel:
        warn("Info: these named views look the same way in SolidCraft, but how far they are zoomed in can differ: "
             + listed(parallel))
    return rows


def _as_listed(collection):
    """The entries of a Fusion collection where the design shows them. `items` would give them as
    they stand in their own component."""
    if hasattr(collection, "item") and hasattr(collection, "count"):
        return [collection.item(index) for index in range(collection.count)]
    return list(collection or [])


def _selected(entity, parts, top):
    """One entry of a selection set as a row, or None when SolidCraft can't be told what it is.
    `parts` has the document key of each component key in an assembly, and is None for a single
    design. A point is stated where the whole design shows it."""
    kind = type_name(entity)
    if kind == "BRepBody":
        row, body, point = {"kind": "body"}, entity, None
    elif kind in ("BRepFace", "BRepEdge"):
        point = entity.pointOnFace if kind == "BRepFace" else entity.pointOnEdge
        row, body = {"kind": "face" if kind == "BRepFace" else "edge"}, entity.body
    elif kind in CONSTRUCTION:
        row, body, point = {"kind": CONSTRUCTION[kind], "name": str(entity.name)}, None, None
    else:
        return None
    if body is not None:
        row["name"] = str(body.name)
        owner = body.parentComponent if parts is not None else None
    else:
        owner = read(entity, "component") or read(entity, "parentComponent") if parts is not None else None
    if parts is not None:
        key = component_key(owner) if owner is not None else None
        if key not in parts:
            return None
        row["document"] = parts[key]
        # Without its placement a point is stated in the component, not in the design.
        if point is not None and key != top and read(entity, "assemblyContext") is None:
            return None
    if point is not None:
        row["point_mm"] = units.point3_mm(point)
        if not _finite(row["point_mm"]):
            return None
    return row


def selection_sets(design, warn, parts=None):
    """The selection sets that a person saved."""
    top = component_key(design.rootComponent) if parts is not None else None
    rows = []
    for found in items(read(design, "selectionSets", "the selection sets", warn)):
        name = text(str(read(found, "name") or ""))[:100].strip() or "Selection set"
        row = {"name": name, "items": [], "others": 0}
        try:
            entities = _as_listed(found.entities)
        except Exception as exc:
            warn(f"Info: the selection set {name} could not be read: {exc}; left out")
            continue
        for entity in entities:
            try:
                item = _selected(entity, parts, top)
            except Exception:
                item = None  # counted, and said with the set
            if item is None:
                row["others"] += 1
            elif item not in row["items"]:
                row["items"].append(item)
        rows.append(row)
    return rows


def note_configurations(design, warn):
    """Name the configurations that aren't exported. The model holds the design as it stands, which
    is the active one."""
    if read(design, "isConfiguredDesign") is not True:
        return
    try:
        table = design.configurationTopTable
        names = [str(row.name) for row in items(table.rows)]
        active = str(table.activeRow.name)
    except Exception as exc:
        warn(f"Info: the design has configurations, but Fusion couldn't list them: {exc}. Only the active one is exported")
        return
    others = list(names)
    if active in others:
        others.remove(active)
    if others:
        warn(f"Info: only the active configuration {active} is exported. Other configurations of the design: {len(others)} "
             f"({listed(others)})")


def note_images(design, warn):
    """Name the canvases and decals of a design without a timeline. With one, each of them is a
    timeline item, which is named where the timeline is read."""
    if not is_direct(design):
        return
    for component in items(read(design, "allComponents")):
        for kind, collection in (("Canvas", "canvases"), ("Decal", "decals")):
            label = str(read(component, "name") or "Component")
            try:
                names = [str(image.name) for image in items(read(component, collection))]
            except Exception as exc:
                warn(f"Info: {label}: its {collection} couldn't be listed: {exc}")
                continue
            for name in names:
                warn(f"Info: {no_shape_notes(kind, f'{label}/{name}', False)[1]}")


def attach(model, design, parts=None):
    """Add what the whole design has to its model. Call it when everything else is read, with the
    timeline marker where the user left it. `parts` has the document key of each component key in an
    assembly."""
    warn = model["warnings"].append
    found = {}

    def selections(design, warn):
        return selection_sets(design, warn, parts)
    for key, reader in (("units", design_units), ("views", named_views), ("selections", selections)):
        try:
            value = reader(design, warn)
        except Exception as exc:
            warn(f"Info: the design's {key} could not be read: {exc}; left out")
            continue
        if value:
            found[key] = value
    note_configurations(design, warn)
    note_images(design, warn)
    if found:
        model["design_data"] = found
    if "assembly" in model:
        own = part_properties(design, warn)
        if own:
            model["properties"] = own
    return model
