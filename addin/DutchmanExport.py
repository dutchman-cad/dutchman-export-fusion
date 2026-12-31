"""Fusion add-in: Utilities > Add-Ins > "Export to SolidCraft...".

Reads the active design's timeline into the neutral Dutchman model, writes it
next to the chosen file, then runs dutchman-export-fusion to make the SolidCraft
command script.
"""

import contextlib
import os
import sys
import traceback
import webbrowser

import adsk.core
import adsk.fusion

_here = os.path.dirname(os.path.realpath(__file__))
if _here not in sys.path:
    sys.path.insert(0, _here)

_LOAD_ERROR = None
try:
    from extract import progress, new_version  # noqa: E402
    from extract.runner import MODIFIED, UNRESTORED, ExportStopped, extract_preserving_design  # noqa: E402
    from extract.runner import LINKED_ASKS, LINKED_QUESTION, RECOMPUTED, has_linked  # noqa: E402
    from extract.runner import reading_again, reading_steps  # noqa: E402
    from extract.runner import check_sentence, export_files, free_script_path, save_design, export_summary, copy_list  # noqa: E402
    from extract import step_counts  # noqa: E402
    from extract.runner import remove_unfinished, summary_box_text, written_files  # noqa: E402
except Exception:
    _LOAD_ERROR = traceback.format_exc()

COMMAND_ID = "dutchmanExportToSolidCraft"
ABOUT_ID = "dutchmanExportAbout"
LIMIT_ID = "dutchmanExportTimeLimit"
PANEL_ID = "SolidScriptsAddinsPanel"

# The oldest SolidCraft that opens every kind of design the exporter writes.
MADE_FOR = "Made for SolidCraft 0.78.0 or newer."

_handlers = []


def _ask_for_path(ui, design_name):
    dlg = ui.createFileDialog()
    dlg.title = "Export to SolidCraft"
    dlg.filter = "SolidCraft design (*.sc)"
    dlg.initialFilename = design_name + ".sc"
    if dlg.showSave() != adsk.core.DialogResults.DialogOK:
        return None
    return free_script_path(dlg.filename)


def _left(model):
    """What the person has to know about the open designs, also when no file is written."""
    return [line for line in model["warnings"]
            if line.startswith((UNRESTORED, RECOMPUTED, LINKED_ASKS)) or line == MODIFIED]


def _write(ui, model, path, again=None, describing=None):
    """(what export_files says, the saved design or None, a sentence about it). After a click on Cancel
    none of the files is left. A click while parts are read again only ends that."""
    before = written_files(path)
    with progress.reporting(progress.Dialog(ui)) as told:
        try:
            result = export_files(model, path, runner=told.run, again=again, describing=describing)
            told.check()
        except progress.Canceled as canceled:
            left = remove_unfinished(path, before)
            if left:
                canceled.notes.append("These unfinished files couldn't be deleted: " + ", ".join(left))
            canceled.notes += [model["error"]] if model.get("error") else _left(model)
            canceled.unchanged = not model.get("error") and not any(
                line.startswith((UNRESTORED, RECOMPUTED)) for line in canceled.notes)
            raise
        design_path, sentence = (save_design(result["script_path"], runner=told.run) if result["emitted"]
                                 else (None, None))
    return result, design_path, sentence


def _export(app, ui):
    if progress.busy():
        _message(ui, "An export is running already.")
        return
    with contextlib.suppress(Exception):
        new_version.checker().start()
    design = adsk.fusion.Design.cast(app.activeProduct)
    if design is None:
        _message(ui, "Open a design first.")
        return
    open_linked = has_linked(design) and _message(ui,
        LINKED_QUESTION, "Linked designs",
        adsk.core.MessageBoxButtonTypes.YesNoButtonType) == adsk.core.DialogResults.DialogYes
    with progress.reporting(progress.Dialog(ui)):
        model = extract_preserving_design(app, design, open_linked=open_linked)
    path = _ask_for_path(ui, model["source"]["document"])
    if not path:
        # Nothing was saved, but the user still has to know when a part couldn't be put back.
        moved = _left(model)
        if moved:
            _message(ui, "\n".join(moved))
        return
    result, design_path, sentence = _write(ui, model, path, reading_again(app, design, open_linked), reading_steps(app, design, open_linked))
    lines = ["Model: " + result["model_path"]]
    if result["emitted"]:
        lines.append("Script: " + result["script_path"])
        if design_path:
            lines.insert(0, "Open this design in SolidCraft: " + design_path)
            lines.insert(1, sentence)
            lines.insert(2, MADE_FOR)
        else:
            lines.insert(0, sentence)
    checked = check_sentence(result, model)
    if checked:
        lines.append(checked)
    if result["validated"] is not None:
        lines += step_counts.lines(model)
    lines += result["messages"]
    # In the box itself: the list below it can be cut off.
    lines += [line for line in model["warnings"] if line.startswith(LINKED_ASKS)]
    summary = export_summary(model)
    notice = _notice()
    answer = _message(ui, summary_box_text(lines, summary, notice=notice[0] if notice else None),
                           "Export summary", adsk.core.MessageBoxButtonTypes.YesNoButtonType)
    if answer == adsk.core.DialogResults.DialogYes:
        try:
            copy_list(summary)
        except Exception as exc:
            _message(ui, "Could not copy the list. The full list is saved in model.json: " + str(exc))
    if notice and new_version.checker().first_offer(notice[1]):
        _offer_release(ui, notice)


def _message(ui, *args):
    with contextlib.suppress(Exception):
        return ui.messageBox(*args)
    return None


def _notice():
    with contextlib.suppress(Exception):
        return new_version.checker().notice(new_version.installed_version())
    return None


def _offer_release(ui, notice):
    if notice:
        with contextlib.suppress(Exception):
            if _message(ui, "Open the release page?", "New version",
                             adsk.core.MessageBoxButtonTypes.YesNoButtonType) == adsk.core.DialogResults.DialogYes:
                webbrowser.open(notice[1])


def _about(ui):
    check = new_version.checker()
    check.start()
    notice = _notice()
    text = (f"Dutchman Export {new_version.installed_version()}\nApache-2.0\n"
            f"Project page: {new_version.PROJECT_PAGE}\n\n"
            "Your designs never leave this computer. When enabled, the add-in asks GitHub for the newest version at most once a day; "
            "it sends no design data, names, or paths. GitHub receives the connection's IP address and the add-in's fixed name. "
            "You can switch this check off here.")
    if notice:
        text += "\n\n" + notice[0]
    # Yes is the highlighted button: Return, Esc, and Cancel close the window without changing anything.
    question = ("Keep the daily new-version check on? Yes keeps it on, No turns it off."
                if check.enabled else
                "Keep the daily new-version check off? Yes keeps it off, No turns it on.")
    if _message(ui, text + "\n\n" + question, "About Dutchman Export",
                     adsk.core.MessageBoxButtonTypes.YesNoCancelButtonType) == adsk.core.DialogResults.DialogNo:
        if not check.set_enabled(not check.enabled):
            _message(ui, "The new-version preference could not be saved. It applies until Fusion closes; check that your settings folder is writable.")
    if check.enabled:
        check.start()
        _offer_release(ui, notice)


def _time_limit(ui):
    check = new_version.checker()
    # Yes is the highlighted button: Return, Esc, and Cancel close the window without changing anything.
    now = ("No time limit is on: an export looks for more editable steps for as long as it takes. That can be hours "
           "for a large design. Cancel in the progress window keeps the result there is.\n\n"
           "Keep it on? Yes keeps it on, No turns it off."
           if check.no_time_limit else
           "No time limit is off: an export stops looking for more editable steps after 30 minutes, or after three times "
           "as long as its first check took. The steps that weren't tried are named, and stay finished shapes.\n\n"
           "Keep it off? Yes keeps it off, No turns it on.")
    if _message(ui, now, "Time limit",
                adsk.core.MessageBoxButtonTypes.YesNoCancelButtonType) == adsk.core.DialogResults.DialogNo:
        if not check.set_no_time_limit(not check.no_time_limit):
            _message(ui, "The time limit could not be saved. It applies until Fusion closes; check that your settings folder is writable.")


def _own_entry():
    """This add-in in Fusion's own list, or None when Fusion runs it from elsewhere."""
    scripts = adsk.core.Application.get().scripts
    here = os.path.normcase(os.path.realpath(_here))
    for index in range(scripts.count):
        entry = scripts.item(index)
        with contextlib.suppress(Exception):
            if entry.isAddIn and os.path.normcase(os.path.realpath(entry.folder)) == here:
                return entry
    return None


def _offer_startup(ui):
    """Fusion keeps an earlier version's "don't run on startup" after an update, whatever the manifest says.

    Asked once, so somebody who switched it off keeps it off."""
    with contextlib.suppress(Exception):
        entry = _own_entry()
        if entry is None or not new_version.checker().first_startup_question() or entry.isRunOnStartup:
            return
        if _message(ui, "Start Dutchman Export together with Fusion from now on? You can change this later in Scripts and Add-Ins "
                        "with Run on Startup.", "Dutchman Export",
                    adsk.core.MessageBoxButtonTypes.YesNoButtonType) == adsk.core.DialogResults.DialogYes:
            entry.isRunOnStartup = True


def _ui():
    with contextlib.suppress(Exception):
        return adsk.core.Application.get().userInterface
    return None


class _ExecuteHandler(adsk.core.CommandEventHandler):
    def notify(self, args):
        ui = _ui()
        if ui is None:
            return
        try:
            _export(adsk.core.Application.get(), ui)
        except progress.Canceled as canceled:
            _message(ui, canceled.message())
        except ExportStopped as stopped:
            _message(ui, str(stopped) + "\n\nDetails:\n" + traceback.format_exc())
        except Exception:
            _message(ui, "Export to SolidCraft failed:\n" + traceback.format_exc())


class _WindowHandler(adsk.core.CommandEventHandler):
    """Opens one of the add-in's own windows, which have nothing to do with a design."""

    def __init__(self, show):
        super().__init__()
        self.show = show

    def notify(self, args):
        ui = _ui()
        if ui is not None:
            with contextlib.suppress(Exception):
                self.show(ui)


class _CreatedHandler(adsk.core.CommandCreatedEventHandler):
    def __init__(self, show=None):
        super().__init__()
        self.show = show

    def notify(self, args):
        try:
            handler = _WindowHandler(self.show) if self.show else _ExecuteHandler()
            args.command.execute.add(handler)
            _handlers.append(handler)
        except Exception:
            pass


def run(context):
    ui = _ui()
    if ui is None:
        return
    try:
        if _LOAD_ERROR:
            raise RuntimeError(_LOAD_ERROR)
        version = new_version.installed_version()  # Identify a missing or broken manifest before registering.
        new_version.refresh_installed_apps(version)
        panel = ui.allToolbarPanels.itemById(PANEL_ID)
        if panel is None:
            raise RuntimeError("Fusion's Add-Ins panel is missing. Switch to the Design workspace and start the add-in again.")
        for command_id, name, description, icon, show in (
                (COMMAND_ID, "Export to SolidCraft...",
                 "Export this design and its timeline as a SolidCraft design.", "export", None),
                (ABOUT_ID, "About Dutchman Export...",
                 "Version, license, privacy, and new releases.", "about", _about),
                (LIMIT_ID, "Time Limit...",
                 "How long an export may look for more editable steps.", "limit", _time_limit)):
            cmd_def = ui.commandDefinitions.itemById(command_id)
            if cmd_def is None:
                cmd_def = ui.commandDefinitions.addButtonDefinition(
                    command_id, name, description, os.path.join(_here, "resources", icon))
            created = _CreatedHandler(show)
            cmd_def.commandCreated.add(created)
            _handlers.append(created)
            if panel.controls.itemById(command_id) is None:
                panel.controls.addCommand(cmd_def)
    except Exception:
        stop(context)
        _message(ui, "Dutchman Export could not start. A required add-in file or Fusion panel could not be loaded. "
                      "The details below name what is missing or failed. Reinstall the add-in through Dutchman, or run "
                      "dutchman-export-fusion install-addin from the downloaded folder, then restart Fusion.\n\n" + traceback.format_exc())
        return
    _offer_startup(ui)


def stop(context):
    ui = _ui()
    if ui is not None:
        for command_id in (COMMAND_ID, ABOUT_ID, LIMIT_ID):
            # Remove the other commands even if a stale control raises an error.
            with contextlib.suppress(Exception):
                panel = ui.allToolbarPanels.itemById(PANEL_ID)
                control = panel.controls.itemById(command_id) if panel else None
                if control:
                    control.deleteMe()
            with contextlib.suppress(Exception):
                cmd_def = ui.commandDefinitions.itemById(command_id)
                if cmd_def:
                    cmd_def.deleteMe()
    _handlers.clear()
