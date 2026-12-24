"""Fusion add-in: Utilities > Add-Ins > "Export to SolidCraft...".

Reads the active design's timeline into the neutral Dutchman model, writes it
next to the chosen file, then runs dutchman-export-fusion to make the SolidCraft
command script.
"""

import os
import sys
import traceback

import adsk.core
import adsk.fusion

_here = os.path.dirname(os.path.realpath(__file__))
if _here not in sys.path:
    sys.path.insert(0, _here)

from extract.runner import MODIFIED, UNRESTORED, ExportStopped, extract_preserving_design  # noqa: E402
from extract.runner import LINKED_ASKS, LINKED_QUESTION, RECOMPUTED, has_linked  # noqa: E402
from extract.runner import export_files, free_script_path, save_design, export_summary, copy_list  # noqa: E402
from extract.runner import summary_box_text  # noqa: E402

COMMAND_ID = "dutchmanExportToSolidCraft"
PANEL_ID = "SolidScriptsAddinsPanel"

_handlers = []


def _ask_for_path(ui, design_name):
    dlg = ui.createFileDialog()
    dlg.title = "Export to SolidCraft"
    dlg.filter = "SolidCraft design (*.sc)"
    dlg.initialFilename = design_name + ".sc"
    if dlg.showSave() != adsk.core.DialogResults.DialogOK:
        return None
    return free_script_path(dlg.filename)


def _export(app, ui):
    design = adsk.fusion.Design.cast(app.activeProduct)
    if design is None:
        ui.messageBox("Open a design first.")
        return
    open_linked = has_linked(design) and ui.messageBox(
        LINKED_QUESTION, "Linked designs",
        adsk.core.MessageBoxButtonTypes.YesNoButtonType) == adsk.core.DialogResults.DialogYes
    model = extract_preserving_design(app, design, open_linked=open_linked)
    path = _ask_for_path(ui, model["source"]["document"])
    if not path:
        # Nothing was saved, but the user still has to know when a part couldn't be put back.
        moved = [line for line in model["warnings"]
                 if line.startswith((UNRESTORED, RECOMPUTED, LINKED_ASKS)) or line == MODIFIED]
        if moved:
            ui.messageBox("\n".join(moved))
        return
    result = export_files(model, path)
    lines = ["Model: " + result["model_path"]]
    if result["emitted"]:
        lines.append("Script: " + result["script_path"])
        design_path, sentence = save_design(result["script_path"])
        if design_path:
            lines.insert(0, "Open this design in SolidCraft: " + design_path)
            lines.insert(1, sentence)
        else:
            lines.insert(0, sentence)
    if result["validated"] is True:
        lines.append("SolidCraft rebuilt the script and the bodies match.")
    elif result["validated"] is False:
        lines.append("SolidCraft rebuilt the script and the bodies do NOT match.")
    lines += result["messages"]
    # In the box itself: the list below it can be cut off.
    lines += [line for line in model["warnings"] if line.startswith(LINKED_ASKS)]
    summary = export_summary(model)
    answer = ui.messageBox(summary_box_text(lines, summary),
                           "Export summary", adsk.core.MessageBoxButtonTypes.YesNoButtonType)
    if answer == adsk.core.DialogResults.DialogYes:
        try:
            copy_list(summary)
        except Exception as exc:
            ui.messageBox("Could not copy the list. The full list is saved in model.json: " + str(exc))


class _ExecuteHandler(adsk.core.CommandEventHandler):
    def notify(self, args):
        app = adsk.core.Application.get()
        ui = app.userInterface
        try:
            _export(app, ui)
        except ExportStopped as stopped:
            ui.messageBox(str(stopped) + "\n\nDetails:\n" + traceback.format_exc())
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
                "Export this design and its timeline as a SolidCraft design.", "",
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
