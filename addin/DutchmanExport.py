"""Fusion add-in: Utilities > "Export to SolidCraft...".

Reads the active design's timeline into the neutral Dutchman model, writes it
next to the chosen file, then runs dutchman-export-fusion to make the SolidCraft
command script.
"""

import os
import sys
import traceback

import adsk.core
import adsk.fusion
import adsk.drawing

_here = os.path.dirname(os.path.realpath(__file__))
if _here not in sys.path:
    sys.path.insert(0, _here)

from extract.drawing import extract_drawing
from extract.runner import extract_preserving_design  # noqa: E402
from extract.runner import SCRIPT_SUFFIX, export_files  # noqa: E402

COMMAND_ID = "dutchmanExportToSolidCraft"
PANEL_ID = "SolidScriptsAddinsPanel"

_handlers = []


def _ask_for_path(ui, design_name):
    dlg = ui.createFileDialog()
    dlg.title = "Export to SolidCraft"
    dlg.filter = "SolidCraft script (*" + SCRIPT_SUFFIX + ")"
    dlg.initialFilename = design_name + SCRIPT_SUFFIX
    if dlg.showSave() != adsk.core.DialogResults.DialogOK:
        return None
    path = dlg.filename
    if not path.endswith(SCRIPT_SUFFIX):
        path = os.path.splitext(path)[0] + SCRIPT_SUFFIX
    return path


def _export(app, ui):
    design = adsk.fusion.Design.cast(app.activeProduct)
    drawing_document = adsk.drawing.DrawingDocument.cast(app.activeDocument)
    if drawing_document is not None:
        drawing = drawing_document.products.itemByProductType("DrawingProductType")

        def extract_reference(document):
            product = adsk.fusion.Design.cast(
                document.products.itemByProductType("DesignProductType"))
            if product is None:
                raise ValueError("referenced document has no readable design")
            return extract_preserving_design(app, product)

        model = extract_drawing(app, drawing_document, drawing, extract_reference, adsk.drawing)
    elif design is not None:
        model = extract_preserving_design(app, design)
    else:
        ui.messageBox("Open a design or drawing first.")
        return
    path = _ask_for_path(ui, model["source"]["document"])
    if not path:
        return
    result = export_files(model, path)
    lines = ["Model: " + result["model_path"]]
    if result["emitted"]:
        lines.append("Script: " + result["script_path"])
    if result["validated"] is True:
        lines.append("SolidCraft rebuilt the script and the bodies match.")
    elif result["validated"] is False:
        lines.append("SolidCraft rebuilt the script and the bodies do NOT match.")
    lines += result["messages"]
    lines += model["warnings"]
    ui.messageBox("\n".join(lines))


class _ExecuteHandler(adsk.core.CommandEventHandler):
    def notify(self, args):
        app = adsk.core.Application.get()
        ui = app.userInterface
        try:
            _export(app, ui)
        except Exception:
            ui.messageBox("Export to SolidCraft failed:\n" + traceback.format_exc())


class _CreatedHandler(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        handler = _ExecuteHandler()
        args.command.execute.add(handler)
        _handlers.append(handler)


def run(context):
    app = adsk.core.Application.get()
    ui = app.userInterface
    try:
        cmd_def = ui.commandDefinitions.itemById(COMMAND_ID)
        if cmd_def is None:
            cmd_def = ui.commandDefinitions.addButtonDefinition(
                COMMAND_ID, "Export to SolidCraft...",
                "Export this design's timeline to a SolidCraft command script.", "",
            )
        created = _CreatedHandler()
        cmd_def.commandCreated.add(created)
        _handlers.append(created)
        panel = ui.allToolbarPanels.itemById(PANEL_ID)
        if panel.controls.itemById(COMMAND_ID) is None:
            panel.controls.addCommand(cmd_def)
    except Exception:
        ui.messageBox("Dutchman export failed to start:\n" + traceback.format_exc())


def stop(context):
    app = adsk.core.Application.get()
    ui = app.userInterface
    try:
        panel = ui.allToolbarPanels.itemById(PANEL_ID)
        control = panel.controls.itemById(COMMAND_ID)
        if control:
            control.deleteMe()
        cmd_def = ui.commandDefinitions.itemById(COMMAND_ID)
        if cmd_def:
            cmd_def.deleteMe()
    except Exception:
        ui.messageBox("Dutchman export failed to stop:\n" + traceback.format_exc())
