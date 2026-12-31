"""Command registration and About use the same API calls as the export button."""

import importlib.util
import json
from pathlib import Path
import struct
from types import SimpleNamespace as NS
import zipfile

import pytest

from test_runner import button  # noqa: F401
from extract import new_version as nv

ROOT = Path(__file__).resolve().parents[2]


class Collection:
    def __init__(self):
        self.items, self.added = {}, []

    def itemById(self, key):
        return self.items.get(key)

    def addButtonDefinition(self, key, name, description, resource):
        self.added.append((key, name, description, resource))
        value = NS(id=key, commandCreated=NS(add=lambda handler: None),
                   deleteMe=lambda: self.items.pop(key))
        self.items[key] = value
        return value

    def addCommand(self, command):
        key = command.id
        self.items[key] = NS(deleteMe=lambda: self.items.pop(key))


@pytest.fixture
def window(button):
    definitions, controls, said = Collection(), Collection(), []
    panel = NS(controls=controls)
    ui = NS(commandDefinitions=definitions, allToolbarPanels=NS(itemById=lambda _: panel),
            messageBox=lambda text, *args: said.append(text))
    button.adsk.core.Application = NS(get=lambda: NS(userInterface=ui))
    return NS(button=button, definitions=definitions, controls=controls, ui=ui, said=said)


def test_commands_use_their_resources_and_stop_removes_both(window):
    window.button.run(None)
    assert not window.said
    assert [row[1] for row in window.definitions.added] == ["Export to SolidCraft...", "About Dutchman Export...",
                                                          "Time Limit..."]
    for row, kind in zip(window.definitions.added, ("export", "about", "limit")):
        assert Path(row[3]) == ROOT / "addin" / "resources" / kind
        assert (Path(row[3]) / "16x16.png").is_file()
    window.button.stop(None)
    assert not window.controls.items and not window.definitions.items
    assert not window.button._handlers


def test_stop_removes_the_other_command_even_if_one_control_is_broken(window):
    window.button.run(None)

    def broken():
        raise RuntimeError("stale control")

    window.controls.items[window.button.COMMAND_ID].deleteMe = broken
    window.button.stop(None)
    assert window.button.ABOUT_ID not in window.controls.items
    assert not window.definitions.items and not window.button._handlers


@pytest.mark.parametrize("failure", ["panel", "manifest", "module"])
def test_startup_failure_names_the_missing_piece_and_reinstall_action(window, monkeypatch, failure):
    if failure == "panel":
        window.ui.allToolbarPanels.itemById = lambda _: None
    elif failure == "module":
        monkeypatch.setattr(window.button, "_LOAD_ERROR", "missing extract module")
    else:
        def missing():
            raise FileNotFoundError("DutchmanExport.manifest")
        monkeypatch.setattr(nv, "installed_version", missing)
    window.button.run(None)
    assert "could not start" in window.said[0]
    assert "install-addin" in window.said[0] and "restart Fusion" in window.said[0]
    assert {"panel": "Add-Ins panel is missing", "module": "missing extract module",
            "manifest": "DutchmanExport.manifest"}[failure] in window.said[0]
    assert not window.definitions.items


def test_broken_fusion_properties_are_guarded(window):
    class Broken:
        @property
        def userInterface(self):
            raise RuntimeError("unavailable")
    window.button.adsk.core.Application = NS(get=Broken)
    window.button.run(None)
    window.button.stop(None)
    window.button._ExecuteHandler().notify(None)
    window.button._WindowHandler(window.button._about).notify(None)


def test_about_has_version_license_privacy_and_persistent_opt_out(window, monkeypatch, tmp_path):
    check = nv.Checker(tmp_path / "settings.json", ask=lambda: pytest.fail("network"))
    monkeypatch.setattr(check, "start", lambda: None)
    monkeypatch.setattr(nv, "checker", lambda: check)
    monkeypatch.setattr(nv, "installed_version", lambda: "0.1.0-preview.23")
    results = window.button.adsk.core.DialogResults
    answers = iter([results.DialogYes, results.DialogCancel, None, results.DialogNo])
    window.ui.messageBox = lambda text, *args: (window.said.append(text) or next(answers))
    for _ in range(3):  # Return presses the highlighted Yes; Cancel and Esc don't change anything either
        window.button._about(window.ui)
        assert check.enabled
    window.said.clear()
    window.button._about(window.ui)
    text, = window.said
    for part in ("0.1.0-preview.23", "Apache-2.0", nv.PROJECT_PAGE, "never leave", "at most once a day",
                 "no design data", "IP address", "check on? Yes keeps it on"):
        assert part in text
    assert not nv.Checker(check.path).enabled
    window.said.clear()
    answers = iter([results.DialogYes, results.DialogNo])
    window.button._about(window.ui)
    assert "check off? Yes keeps it off" in window.said[0]
    assert not nv.Checker(check.path).enabled
    window.button._about(window.ui)
    assert nv.Checker(check.path).enabled


def test_the_time_limit_is_on_until_somebody_turns_it_off(window, monkeypatch, tmp_path):
    check = nv.Checker(tmp_path / "settings.json", ask=lambda: pytest.fail("network"))
    monkeypatch.setattr(nv, "checker", lambda: check)
    results = window.button.adsk.core.DialogResults
    answers = iter([results.DialogYes, results.DialogCancel, None, results.DialogNo, results.DialogYes, results.DialogNo])
    window.ui.messageBox = lambda text, *args: (window.said.append(text) or next(answers))
    for _ in range(3):
        window.button._time_limit(window.ui)
        assert not check.no_time_limit
    window.button._time_limit(window.ui)
    assert "No time limit is off" in window.said[-1]
    assert nv.Checker(check.path).no_time_limit and nv.Checker(check.path).enabled
    window.button._time_limit(window.ui)
    assert "No time limit is on" in window.said[-1] and check.no_time_limit
    window.button._time_limit(window.ui)
    assert not nv.Checker(check.path).no_time_limit


def test_about_shows_one_notice_and_opens_the_release_only_when_asked(window, monkeypatch):
    notice = ("New version 0.1.1 is available (installed: 0.1.0).", nv.PROJECT_PAGE + "/releases/tag/v0.1.1")
    monkeypatch.setattr(window.button, "_notice", lambda: notice)
    monkeypatch.setattr(nv, "checker", lambda: NS(start=lambda: None, enabled=True))
    opened = []
    monkeypatch.setattr(window.button.webbrowser, "open", opened.append)
    answers = iter([0, window.button.adsk.core.DialogResults.DialogYes])
    window.ui.messageBox = lambda text, *args: (window.said.append(text) or next(answers))
    window.button._about(window.ui)
    assert window.said[0].count(notice[0]) == 1
    assert opened == [notice[1]]


@pytest.mark.parametrize("answer, was, asks, becomes", [("yes", False, 1, True), ("no", False, 1, False), ("yes", True, 0, True)])
def test_an_update_asks_once_whether_to_start_with_fusion(window, monkeypatch, tmp_path, answer, was, asks, becomes):
    """Fusion's own list keeps the earlier version's setting; the manifest doesn't change it."""
    core = window.button.adsk.core
    ours = NS(isAddIn=True, folder=str(ROOT / "addin"), isRunOnStartup=was)
    other = NS(isAddIn=True, folder=str(tmp_path), isRunOnStartup=False)
    entries = [NS(isAddIn=False), other, ours]
    core.Application = NS(get=lambda: NS(userInterface=window.ui, scripts=NS(count=len(entries), item=lambda i: entries[i])))
    window.ui.messageBox = lambda text, *args: (window.said.append(text)
                                                or (core.DialogResults.DialogYes if answer == "yes" else None))
    path = tmp_path / "settings.json"
    monkeypatch.setattr(nv, "checker", lambda: nv.Checker(path))
    window.button.run(None)
    assert len(window.said) == asks and all("together with Fusion" in text for text in window.said)
    assert ours.isRunOnStartup is becomes and other.isRunOnStartup is False
    ours.isRunOnStartup = False  # switched off on purpose: it stays off, and nobody asks again
    window.button.run(None)
    assert len(window.said) == asks and ours.isRunOnStartup is False


def test_no_startup_question_when_the_answer_could_not_be_kept(window, monkeypatch, tmp_path):
    ours = NS(isAddIn=True, folder=str(ROOT / "addin"), isRunOnStartup=False)
    window.button.adsk.core.Application = NS(get=lambda: NS(userInterface=window.ui, scripts=NS(count=1, item=lambda _: ours)))
    check = nv.Checker(tmp_path / "settings.json")
    monkeypatch.setattr(check, "_save", lambda: (_ for _ in ()).throw(OSError("read only")))
    monkeypatch.setattr(nv, "checker", lambda: check)
    window.button.run(None)
    assert not window.said and ours.isRunOnStartup is False


def test_optional_update_errors_never_break_export_messages(window, monkeypatch):
    def broken():
        raise OSError("settings unreadable")
    monkeypatch.setattr(nv, "checker", broken)
    assert window.button._notice() is None


def test_manifest_starts_by_default_and_version_is_read_from_it():
    manifest = json.loads((ROOT / "addin" / "DutchmanExport.manifest").read_text())
    assert manifest["runOnStartup"] is True
    assert nv.installed_version() == manifest["version"]


def test_package_carries_every_icon_and_release_checker(tmp_path):
    spec = importlib.util.spec_from_file_location("package_icons", ROOT / "scripts" / "package.py")
    pack = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pack)
    binary = tmp_path / "exporter"
    binary.write_bytes(b"synthetic executable")
    for system in ("windows", "macos", "linux"):
        archive = pack.package(ROOT, binary, "0.1.0", system, tmp_path)
        with zipfile.ZipFile(archive) as zipped:
            prefix = archive.stem + "/DutchmanExport/"
            for command in ("export", "about"):
                folder = ROOT / "addin" / "resources" / command
                for name in ("icon.svg", "icon-dark.svg"):
                    assert zipped.read(prefix + f"resources/{command}/{name}") == (folder / name).read_bytes()
                for size in (16, 32, 64):
                    for theme in ("", "-dark"):
                        for scale in ("", "@2x"):
                            name = f"{size}x{size}{theme}{scale}.png"
                            content = zipped.read(prefix + f"resources/{command}/{name}")
                            assert content == (folder / name).read_bytes()
                            assert content[:8] == b"\x89PNG\r\n\x1a\n"
                            pixels = size * (2 if scale else 1)
                            assert struct.unpack(">II", content[16:24]) == (pixels, pixels)
                            assert content[25] == 6  # RGBA, including transparency
            assert zipped.read(prefix + "extract/new_version.py") == (ROOT / "addin/extract/new_version.py").read_bytes()


def test_the_export_summary_shows_the_cached_notice_and_preserves_copy(window, monkeypatch, tmp_path):
    button = window.button
    path = str(tmp_path / "part.solidcraft.json")
    model = {"warnings": [], "source": {"document": "part"}}
    monkeypatch.setattr(button, "extract_preserving_design", lambda *a, **k: model)
    monkeypatch.setattr(button, "has_linked", lambda design: False)
    monkeypatch.setattr(button, "_ask_for_path", lambda *a: path)
    monkeypatch.setattr(button, "reading_again", lambda *a: None)
    monkeypatch.setattr(button, "reading_steps", lambda *a: None)
    monkeypatch.setattr(button, "_write", lambda *a: (
        dict(model_path="part.model.json", script_path=path, emitted=False, validated=None, messages=[]), None, None))
    monkeypatch.setattr(button, "export_summary", lambda model: "full list")
    copied, opened = [], []
    monkeypatch.setattr(button, "copy_list", copied.append)
    notice = ("New version 0.1.1 is available (installed: 0.1.0).", nv.PROJECT_PAGE + "/releases/tag/v0.1.1")
    monkeypatch.setattr(button, "_notice", lambda: notice)
    check = nv.Checker(path=tmp_path / "new-version.json", ask=lambda: None)
    monkeypatch.setattr(button.new_version, "checker", lambda: check)
    monkeypatch.setattr(check, "start", lambda: None)
    monkeypatch.setattr(button.webbrowser, "open", opened.append)
    answers = iter([button.adsk.core.DialogResults.DialogYes, 0])
    window.ui.messageBox = lambda text, *args: (window.said.append(text) or next(answers))
    button._export(NS(activeProduct=NS()), window.ui)
    assert window.said[0].startswith(notice[0])
    assert window.said[0].count(notice[0]) == 1
    assert window.said[1] == "Open the release page?"
    assert copied == ["full list"] and not opened

    # The next export keeps the line and doesn't ask about the same version again.
    window.said.clear()
    answers = iter([0])
    window.ui.messageBox = lambda text, *args: (window.said.append(text) or next(answers))
    button._export(NS(activeProduct=NS()), window.ui)
    assert len(window.said) == 1 and window.said[0].startswith(notice[0])
    assert not nv.Checker(path=tmp_path / "new-version.json").first_offer(notice[1])
