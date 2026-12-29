#!/usr/bin/env python3
"""Exercise actual release installers in scratch folders; never use a real Fusion profile."""
import argparse
import hashlib
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import time
import zipfile

APP = "Install Dutchman Export.app"


def run(*args, **kwargs):
    return subprocess.run(list(map(str, args)), check=True, timeout=180, **kwargs)


def require_both_processors(binary):
    archs = subprocess.run(["lipo", "-archs", str(binary)], check=True, timeout=60, capture_output=True, text=True).stdout.split()
    if sorted(archs) != ["arm64", "x86_64"]:
        raise ValueError(f"{Path(binary).name} runs on {archs}, not on arm64 and x86_64")


def expected_files(archive):
    expected = {}
    with zipfile.ZipFile(archive) as package:
        for name in package.namelist():
            relative = name.partition("/")[2]
            if relative.startswith("DutchmanExport/") and not name.endswith("/"):
                expected[relative.removeprefix("DutchmanExport/")] = hashlib.sha256(package.read(name)).hexdigest()
            elif relative.startswith("bin/") and not name.endswith("/"):
                expected[relative] = hashlib.sha256(package.read(name)).hexdigest()
    if "DutchmanExport.py" not in expected or not any(name.startswith("bin/") for name in expected):
        raise ValueError("archive does not hold the add-in and program")
    return expected


def compare(target, expected):
    actual = {p.relative_to(target).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in target.rglob("*") if p.is_file()}
    if actual != expected:
        missing = sorted(expected.keys() - actual.keys())
        extra = sorted(actual.keys() - expected.keys())
        changed = sorted(k for k in actual.keys() & expected.keys() if actual[k] != expected[k])
        raise ValueError(f"payload differs from zip: missing={missing}, extra={extra}, changed={changed}")


def seed(addins):
    target = addins / "DutchmanExport"
    target.mkdir(parents=True)
    (target / "obsolete.py").write_text("# earlier version\n")
    (target / "bin").mkdir()
    (target / "bin/obsolete").write_bytes(b"old program")


def check_windows(installer, archive, scratch):
    profile = scratch / "profile"
    api = profile / "Roaming/Autodesk/Autodesk Fusion 360/API"
    support = profile / "Local/DutchmanExportInstaller"
    addins = api / "AddIns"
    expected = expected_files(archive)
    flags = ("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", "/PROFILE=" + str(profile))
    env = dict(os.environ, APPDATA=str(profile / "Roaming"), LOCALAPPDATA=str(profile / "Local"))
    # A missing Fusion profile must fail before either payload or support files are written.
    refused = subprocess.run([str(installer), *flags, "/LOG=" + str(scratch / "missing.log")],
                             env=env, timeout=180)
    if refused.returncode == 0 or api.exists() or support.exists():
        raise ValueError("installer did not refuse a missing Fusion folder cleanly")
    api.mkdir(parents=True)
    sibling = addins / "OtherAddin"
    sibling.mkdir(parents=True)
    (sibling / "keep.txt").write_bytes(b"unrelated add-in")

    def install(label):
        run(installer, *flags, "/LOG=" + str(scratch / (label + ".log")), env=env)
        compare(addins / "DutchmanExport", expected)
        for name in (".DutchmanExport-new", ".DutchmanExport-old"):
            if (addins / name).exists():
                raise ValueError("upgrade left staging files behind")

    import winreg
    key_name = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\DutchmanExportFusion_is1"

    settings = profile / "Roaming/dutchman-export-fusion"

    def uninstall(label):
        settings.mkdir()
        (settings / "new-version.json").write_text("{}")
        run("powershell", "-NoProfile", "-File", Path(__file__).with_name("uninstall.ps1"),
            "-Program", support / "unins000.exe", "-Log", scratch / (label + ".log"), env=env)
        if (addins / "DutchmanExport").exists() or support.exists() or settings.exists():
            raise ValueError("uninstall left files behind")
        if (sibling / "keep.txt").read_bytes() != b"unrelated add-in" or sorted(p.name for p in addins.iterdir()) != ["OtherAddin"]:
            raise ValueError("uninstall changed another add-in or left staging files")
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_name):
                pass
        except FileNotFoundError:
            return
        raise ValueError("uninstall left the Installed apps entry behind")

    install("fresh")
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_name) as key:
        def value(name):
            return winreg.QueryValueEx(key, name)[0]
        version = archive.name.removeprefix("dutchman-export-fusion-").removesuffix("-windows.zip")
        installed_bytes = sum(p.stat().st_size for p in (addins / "DutchmanExport").rglob("*") if p.is_file())
        if (value("Publisher") != "Dutchman contributors" or value("DisplayVersion") != version
                or value("EstimatedSize") * 1024 < installed_bytes
                or not Path(value("DisplayIcon").strip('"')).is_file()):
            raise ValueError("Installed apps metadata is incomplete")
    (addins / "DutchmanExport/obsolete.py").write_bytes(b"stale")
    install("upgrade")
    uninstall("uninstall")
    seed(addins)
    install("unmanaged-upgrade")
    uninstall("unmanaged-uninstall")


def check_macos(installer, archive, scratch):
    run("hdiutil", "verify", installer)
    # Mounted where Finder mounts it: only there does the window find its background.
    attached = plistlib.loads(run("hdiutil", "attach", "-readonly", "-plist", installer, capture_output=True).stdout)
    mount, = (Path(entry["mount-point"]) for entry in attached["system-entities"] if "mount-point" in entry)
    try:
        visible = sorted(p.name for p in mount.iterdir() if not p.name.startswith("."))
        if visible != [APP]:
            raise ValueError("the image must contain one visible installer app")
        if not (mount / ".VolumeIcon.icns").is_file():
            raise ValueError("missing volume icon")
        # Verify the actual DS_Store rather than accepting a successful hdiutil invocation.
        from ds_store import DSStore
        with DSStore.open(str(mount / ".DS_Store"), "r") as store:
            if tuple(store[APP]["Iloc"]) != (360, 190):
                raise ValueError("disk image icon layout is missing")
            if not store["."]["icvp"].get("backgroundImageAlias"):
                raise ValueError("disk image background layout is missing")
        app = mount / APP
        run("codesign", "--verify", "--deep", "--strict", app)
        with (app / "Contents/Info.plist").open("rb") as file:
            info = plistlib.load(file)
        executable = app / "Contents/MacOS" / info["CFBundleExecutable"]
        helper = app / "Contents/Helpers/dutchman-export-fusion"
        for binary in (helper, executable):
            require_both_processors(binary)
        addins = scratch / "scratch AddIns"
        expected = expected_files(archive)
        for upgrade in (False, True):
            if upgrade:
                (addins / "DutchmanExport/obsolete.py").write_bytes(b"stale")
            run(executable, "--app-dir", addins)
            compare(addins / "DutchmanExport", expected)
        if sorted(p.name for p in addins.iterdir()) != ["DutchmanExport"]:
            raise ValueError("upgrade left staging files behind")
        # Capture if a desktop is present; a denied capture is reported, never passed off as evidence.
        report = scratch / "screenshots.txt"
        try:
            script = ('on run argv\ntell application "Finder"\nactivate\n'
                      'set imageFolder to (POSIX file (item 1 of argv)) as alias\n'
                      'open imageFolder\nreturn id of container window of imageFolder\nend tell\nend run')
            window = run("osascript", "-e", script, mount, capture_output=True, text=True).stdout.strip()
            if not window.isdigit():
                raise ValueError("Finder did not return a window id")
            for look, dark in (("light", "false"), ("dark", "true")):
                run("osascript", "-e", 'tell application "System Events" to tell appearance preferences to set dark mode to ' + dark)
                time.sleep(3)
                picture = scratch / f"dmg-window-{look}.png"
                run("screencapture", "-x", "-l", window, picture)
                if not picture.is_file():
                    raise ValueError("capture did not produce a picture")
            report.write_text("DMG window: captured in light and dark; inspect both pictures. A build machine's Finder may leave out the background: look at the image on a real Mac, too.\n")
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            report.write_text("DMG window screenshot unavailable on this runner: " + str(error) + "\n")
    finally:
        run("hdiutil", "detach", mount)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--installer", type=Path, required=True)
    p.add_argument("--archive", type=Path, required=True)
    p.add_argument("--scratch", type=Path, required=True)
    args = p.parse_args()
    args.scratch = args.scratch.resolve()
    args.scratch.mkdir(parents=True, exist_ok=False)
    check = check_windows if sys.platform == "win32" else check_macos
    try:
        check(args.installer.resolve(), args.archive, args.scratch)
    except Exception as error:
        (args.scratch / "checks.txt").write_text("Installer checks failed: " + str(error) + "\n")
        raise
    (args.scratch / "checks.txt").write_text("Installer payload matches the zip; replacement and platform checks passed.\n")


if __name__ == "__main__":
    main()
