"""Fusion probe: the flange facts that the add-in works out or refuses until they are measured.

Run it from Fusion's Scripts and Add-Ins dialog with a design of made-up flanges open and the timeline
marker at its end. It only reads: it opens no dialog, moves nothing, and saves nothing. The result goes
to Fusion's Text Commands window as one JSON line for each flange.

Useful designs: a 100 x 60 x 1 mm base flange with bend radius 2 and one edge flange after it, of

1. bend position Tangent to Side, and one of Legacy, at 60, 90, and 120 degrees: `inset_mm`;
2. a symmetric and a two-sided width: `span_mm`;
3. a Straight relief of 3 x 4 mm as an override of the flange: the members of `bendReliefOverride`;
4. that relief beside a strip of sheet 2 mm wide: `volume_mm3`;
5. that relief with bend position Tangent to Side, and on a full edge that ends at an inside corner
   of the sheet: `volume_mm3`;
6. a Round relief of 3 x 4 mm beside a partial width: `volume_mm3`;
7. two offsets of 5 and 12 mm on the far edge of an earlier flange: `span_mm`;
8. two offsets on two edges that meet at a corner, 0 at the corner: `span_mm`, `volume_mm3`.
"""
import json

import adsk.core
import adsk.fusion


def members(thing):
    """What an object states about itself; a value that Fusion refuses is given with its message."""
    found = {}
    for name in dir(thing):
        if name.startswith("_") or name in ("this", "thisown", "cast", "classType", "objectType", "isValid"):
            continue
        try:
            value = getattr(thing, name)
        except Exception as error:
            found[name] = "error: " + str(error).strip()[:120]
            continue
        if callable(value):
            continue
        value = getattr(value, "value", value)
        found[name] = value if isinstance(value, (bool, int, float, str, type(None))) else type(value).__name__
    return found


def bends(feature):
    """Each bend cylinder of the flange: its radius, axis, and the box of its vertices, in mm."""
    rows = []
    for face in feature.faces:
        cylinder = adsk.core.Cylinder.cast(face.geometry)
        if cylinder is None:
            continue
        points = [vertex.geometry for vertex in face.vertices]
        rows.append(dict(
            radius_mm=cylinder.radius * 10, axis=[cylinder.axis.x, cylinder.axis.y, cylinder.axis.z],
            # On the 100 x 60 mm sheet, the distance of this point from the side of the sheet is inset_mm.
            inset_mm_from_origin=[c * 10 for c in (cylinder.origin.x, cylinder.origin.y, cylinder.origin.z)],
            span_mm=[[min(getattr(p, a) for p in points) * 10, max(getattr(p, a) for p in points) * 10]
                     for a in "xyz"] if points else None))
    return rows


def run(context):
    app = adsk.core.Application.get()
    design = adsk.fusion.Design.cast(app.activeProduct)
    for component in design.allComponents:
        for feature in component.features:
            if feature.objectType != "adsk::fusion::FlangeFeature":
                continue
            row = dict(name=feature.name, definition_type=int(feature.definitionType))
            row["definition"] = members(feature.definition)
            try:
                row["edges"] = [members(edge) for edge in feature.definition.edgeDefinitions]
            except Exception as error:
                row["edges"] = str(error)
            for name in ("bendReliefOverride", "twoBendCornerOverride"):
                try:
                    row[name] = members(getattr(feature, name))
                except Exception as error:
                    row[name] = str(error)
            row["rule"] = members(component.activeSheetMetalRule)
            row["bends"] = bends(feature)
            row["volume_mm3"] = [body.volume * 1000 for body in feature.bodies]
            app.log(json.dumps(row))
