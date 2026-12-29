"""Payload comparisons and disk-image assembly with tiny stand-in programs; no Fusion needed."""
import importlib.util
import os
from pathlib import Path
import plistlib
import shutil
import struct
import sys
from types import SimpleNamespace
import zipfile

import pytest

ROOT = Path(__file__).resolve().parents[2]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts/installers" / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


checker = load("check")
macos = load("macos")


@pytest.fixture
def payload(tmp_path):
    archive = tmp_path / "package.zip"
    files = {"DutchmanExport.py": b"# entry point\n", "extract/model.py": b"# model\n",
             "bin/dutchman-export-fusion": b"stand-in universal program"}
    with zipfile.ZipFile(archive, "w") as package:
        for name, data in files.items():
            relative = name if name.startswith("bin/") else "DutchmanExport/" + name
            package.writestr("package/" + relative, data)
        package.writestr("package/README.md", b"not installed")
        package.writestr("package/Install.command", b"not installed")
    target = tmp_path / "AddIns/DutchmanExport"
    for name, data in files.items():
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return archive, target


def test_installed_payload_includes_the_exact_program_and_no_archive_extras(payload):
    archive, target = payload
    checker.compare(target, checker.expected_files(archive))


@pytest.mark.parametrize("change", ["missing", "stale", "changed-program", "changed-addin"])
def test_payload_comparison_refuses_incomplete_upgrades(payload, change):
    archive, target = payload
    if change == "missing":
        (target / "extract/model.py").unlink()
    elif change == "stale":
        (target / "obsolete.py").write_bytes(b"earlier version")
    elif change == "changed-program":
        (target / "bin/dutchman-export-fusion").write_bytes(b"different architecture")
    else:
        (target / "DutchmanExport.py").write_bytes(b"different entry point")
    with pytest.raises(ValueError, match="payload differs from zip"):
        checker.compare(target, checker.expected_files(archive))


def test_an_archive_without_the_program_is_refused(tmp_path):
    archive = tmp_path / "incomplete.zip"
    with zipfile.ZipFile(archive, "w") as package:
        package.writestr("package/DutchmanExport/DutchmanExport.py", b"# entry point")
    with pytest.raises(ValueError, match="add-in and program"):
        checker.expected_files(archive)


@pytest.mark.parametrize("layout_fails", [False, True])
def test_disk_image_contains_one_installer_using_the_zip_program(payload, tmp_path, monkeypatch, layout_fails):
    archive, _ = payload
    artwork = tmp_path / "artwork"
    artwork.mkdir()
    for size in (16, 32, 64, 128, 256, 512, 1024):
        (artwork / f"icon-{size}.png").write_bytes(b"stand-in icon")
    calls = []
    monkeypatch.setattr(macos, "run", lambda *args: calls.append(tuple(map(str, args))))
    monkeypatch.setattr(macos, "require_both_processors", lambda binary: calls.append(("archs", Path(binary).name)))
    work = tmp_path / "dmg-build"
    output = tmp_path / "release.dmg"

    def build_dmg(path, volume, settings):
        assert settings["files"] == [str(work / "stage" / macos.APP)]
        assert volume.endswith("1.2.3-preview.1")
        if layout_fails:
            raise RuntimeError("layout unavailable")
        Path(path).write_bytes(b"stand-in disk image")

    monkeypatch.setitem(sys.modules, "dmgbuild", SimpleNamespace(build_dmg=build_dmg))
    if layout_fails:
        with pytest.raises(RuntimeError, match="layout unavailable"):
            macos.build(archive, "1.2.3-preview.1", artwork, output, work)
        assert not output.exists()
        assert not any(call[:2] == ("hdiutil", "create") for call in calls)
        return
    macos.build(archive, "1.2.3-preview.1", artwork, output, work)
    assert [p.name for p in (work / "stage").iterdir()] == [macos.APP]
    app = work / "stage" / macos.APP
    assert (app / "Contents/Helpers/dutchman-export-fusion").read_bytes() == b"stand-in universal program"
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    assert info["CFBundleVersion"] == "1.2.3"
    assert ("hdiutil", "verify", str(output)) in calls and ("archs", "dutchman-export-fusion") in calls


def test_artwork_renders_required_image_sizes_and_icon_formats(tmp_path, monkeypatch):
    if not (shutil.which("rsvg-convert") and (shutil.which("magick") or (shutil.which("convert") if os.name != "nt" else None))):
        pytest.skip("rsvg-convert and ImageMagick are required for the artwork build")
    monkeypatch.setenv("MAGICK_TEMPORARY_PATH", str(tmp_path))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    output = tmp_path / "artwork"
    load("artwork").render(output)
    for name, size in (("background.png", (720, 540)), ("background@2x.png", (1440, 1080)),
                       ("icon-1024.png", (1024, 1024))):
        data = (output / name).read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        assert struct.unpack(">II", data[16:24]) == size
    for name, size in (("wizard.bmp", (164, 314)), ("wizard-small.bmp", (55, 55)),
                       ("wizard@2x.bmp", (328, 628)), ("wizard-small@2x.bmp", (110, 110))):
        data = (output / name).read_bytes()
        assert data[:2] == b"BM"
        assert struct.unpack("<ii", data[18:26]) == size
        assert struct.unpack("<I", data[30:34]) == (0,)  # no compression
    ico = (output / "installer.ico").read_bytes()
    reserved, kind, count = struct.unpack("<HHH", ico[:6])
    assert (reserved, kind) == (0, 1)
    assert count >= 4
    for index in range(count):
        entry = struct.unpack("<BBBBHHII", ico[6 + 16 * index:22 + 16 * index])
        width, height = entry[:2]
        length, offset = entry[-2:]
        image = ico[offset:offset + length]
        assert image[:8] == b"\x89PNG\r\n\x1a\n"
        assert struct.unpack(">II", image[16:24]) == (width or 256, height or 256)


def test_return_does_not_install_over_a_running_fusion():
    setup = (ROOT / "scripts/installers/windows.iss").read_text(encoding="utf-8")
    line, = [line for line in setup.splitlines() if "Continue without closing Fusion?" in line]
    assert "MB_YESNO or MB_DEFBUTTON2, IDYES) = IDYES" in line  # No is highlighted; a silent setup goes on
    mac = (ROOT / "scripts/installers/Install.swift").read_text(encoding="utf-8")
    assert 'addButton(withTitle: "Continue").keyEquivalent = ""' in mac
    assert 'addButton(withTitle: "Cancel").keyEquivalent = "\\r"' in mac
