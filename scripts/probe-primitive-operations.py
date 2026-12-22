"""Fusion probe: can a box, cylinder, or other primitive step's `operation` be read?

Run it twice from Fusion's Scripts and Add-Ins dialog, after setting OUTPUT and ADDIN below.

1. The first run opens a new, empty design. It writes which primitive classes of this Fusion have
   `operation`, and whether their collections can make a step. Then it makes six blocks and lists
   the eight primitives to draw by hand, because we know of no documented call that makes one.
2. The second run, with that design still open, writes each step's type, whether its `operation` can
   be read, and the step as the add-in exports it.

It never saves the design or touches another one, and it writes files only below OUTPUT.
"""
import json
import os
import sys
import tempfile
import traceback

import adsk.core
import adsk.fusion

OUTPUT = ""  # an existing, empty folder; everything is written below it
ADDIN = ""   # the `addin` folder of this repository

MARK = "PrimitiveOperationProbe"
KINDS = ("Box", "Cylinder", "Sphere", "Torus", "Coil", "Pipe")
OPERATIONS = ("new", "join", "cut", "intersect")
SPACING = 10.0  # cm between two places
BLOCK = 4.0     # cm


def describe_api(design, say):
    for kind in KINDS:
        found = getattr(adsk.fusion, kind + "Feature", None)
        say(f"{kind}Feature: " + ("no such class" if found is None else
                                  f"has operation: {'operation' in dir(found)}; members: "
                                  + ", ".join(n for n in dir(found) if not n.startswith("_"))))
        name = kind.lower() + "Features"
        collection = getattr(design.rootComponent.features, name, None)
        for call in ("createInput", "add"):
            method = getattr(collection, call, None)
            say(f"  {name}.{call}: " + ("missing" if method is None else str(method.__doc__)))


def add_block(root, x):
    sketch = root.sketches.add(root.xYConstructionPlane)
    half = BLOCK / 2
    sketch.sketchCurves.sketchLines.addTwoPointRectangle(
        adsk.core.Point3D.create(x - half, -half, 0), adsk.core.Point3D.create(x + half, half, 0))
    extrudes = root.features.extrudeFeatures
    made = extrudes.createInput(sketch.profiles.item(0), adsk.fusion.FeatureOperations.NewBodyFeatureOperation)
    made.setSymmetricExtent(adsk.core.ValueInput.createByReal(BLOCK), True)
    extrudes.add(made)
    sketch.isVisible = False


def prepare(app, say):
    app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)
    design = adsk.fusion.Design.cast(app.activeProduct)
    root = design.rootComponent
    if root.bRepBodies.count or root.occurrences.count:
        raise RuntimeError("the new design isn't empty")
    design.designType = adsk.fusion.DesignTypes.ParametricDesignType
    design.attributes.add(MARK, "ready", "1")
    describe_api(design, say)
    say("\nDraw these on the XY plane, each 10 mm high and upward, then run this script again:")
    for index in range(8):
        kind, operation = ("box", "cylinder")[index // 4], OPERATIONS[index % 4]
        x = index * SPACING
        if operation != "new":
            add_block(root, x)
        # A join must stand out of the block, or it changes nothing. The others are inside it.
        middle = x + BLOCK / 2 if operation == "join" else x
        size = "20 x 20 mm" if kind == "box" else "20 mm in diameter"
        say(f"  {index + 1}. {kind}, {size}, centered at X {middle * 10:g} mm, Y 0 mm, operation {operation}")


def read(design, say):
    sys.dont_write_bytecode = True
    tempfile.tempdir = OUTPUT
    if ADDIN not in sys.path:
        sys.path.insert(0, ADDIN)
    from extract.common import Context, type_name
    from extract.model import extract_timeline
    timeline = design.timeline
    steps = []
    for index in range(timeline.count):
        item = timeline.item(index)
        if getattr(item, "isGroup", False):
            continue
        feature = item.entity
        if type_name(feature) not in [kind + "Feature" for kind in KINDS]:
            continue
        try:
            operation = f"yes: {feature.operation}"
        except Exception as exc:
            operation = f"no: {type(exc).__name__}: {exc}"
        steps.append((item.name, feature.objectType, operation, feature.faces.count))
    context = Context()
    context.design, context.step_directory = design, OUTPUT
    rows = extract_timeline(design, context)
    for name, kind, operation, faces in steps:
        say(f"\n{name}\n  type: {kind}\n  operation can be read: {operation}\n  faces: {faces}")
        for row in rows:
            if row["name"] in (name, name + " profile"):
                say("  exported: " + json.dumps(row))
    say(f"\n{len(steps)} primitive steps; 8 were asked for")
    for note in context.warnings:
        say("note: " + note)


def run(_context):
    app = adsk.core.Application.get()
    ui = app.userInterface
    if not os.path.isabs(OUTPUT) or not os.path.isdir(OUTPUT) or not os.path.isdir(ADDIN):
        ui.messageBox("Set OUTPUT and ADDIN at the top of the script to existing folders first.")
        return
    design = adsk.fusion.Design.cast(app.activeProduct)
    second = design is not None and design.attributes.itemByName(MARK, "ready") is not None
    lines = []
    try:
        if second:
            read(design, lines.append)
        else:
            prepare(app, lines.append)
    except Exception:
        lines.append(traceback.format_exc())
    path = os.path.join(OUTPUT, "2-steps.txt" if second else "1-api.txt")
    with open(path, "w", encoding="utf-8") as stream:
        stream.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    ui.messageBox(("\n".join(lines[-9:]) + "\n\n" if not second else "") + "Written to " + path)
