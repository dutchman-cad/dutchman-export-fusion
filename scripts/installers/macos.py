#!/usr/bin/env python3
"""Build a signed universal installer app and a styled, verified disk image."""
import argparse
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parents[2]
APP = "Install Dutchman Export.app"


def run(*args):
    subprocess.run(list(map(str, args)), check=True, timeout=300)


def require_both_processors(binary):
    archs = subprocess.run(["lipo", "-archs", str(binary)], check=True, timeout=60, capture_output=True, text=True).stdout.split()
    if sorted(archs) != ["arm64", "x86_64"]:
        raise ValueError(f"{Path(binary).name} runs on {archs}, not on arm64 and x86_64")


def build(archive, version, artwork, output, work):
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.-]+)?", version):
        raise ValueError("expected a release version")
    work.mkdir(parents=True, exist_ok=False)
    stage = work / "stage"
    app = stage / APP
    contents = app / "Contents"
    resources = contents / "Resources"
    helpers = contents / "Helpers"
    helpers.mkdir(parents=True)
    resources.mkdir()
    (contents / "MacOS").mkdir()
    helper = helpers / "dutchman-export-fusion"
    # Use exactly the signed universal program that went into the zip.
    with zipfile.ZipFile(archive) as package:
        name, = (name for name in package.namelist() if name.endswith("/bin/dutchman-export-fusion"))
        helper.write_bytes(package.read(name))
    helper.chmod(0o755)
    require_both_processors(helper)
    run("codesign", "--verify", "--strict", helper)
    launchers = []
    for arch in ("arm64", "x86_64"):
        binary = work / ("installer-" + arch)
        # Plain dialogs and a child process need no back-ported Swift runtime.
        run("swiftc", "-O", "-runtime-compatibility-version", "none", "-target", arch + "-apple-macos11.0", ROOT / "scripts/installers/Install.swift", "-o", binary)
        launchers.append(binary)
    run("lipo", "-create", *launchers, "-output", contents / "MacOS/Install")
    # A complete set from Apple's own tool: macOS draws a gray plate around an icon with missing sizes.
    iconset = work / "installer.iconset"
    iconset.mkdir()
    for size in (16, 32, 128, 256, 512):
        shutil.copyfile(artwork / f"icon-{size}.png", iconset / f"icon_{size}x{size}.png")
        shutil.copyfile(artwork / f"icon-{size * 2}.png", iconset / f"icon_{size}x{size}@2x.png")
    icon = resources / "installer.icns"
    run("iconutil", "-c", "icns", iconset, "-o", icon)
    shutil.copyfile(ROOT / "LICENSE", resources / "LICENSE")
    info = {
        "CFBundleName": "Install Dutchman Export", "CFBundleDisplayName": "Install Dutchman Export",
        "CFBundleIdentifier": "io.github.dutchman-cad.export-fusion-installer",
        "CFBundleExecutable": "Install", "CFBundleIconFile": "installer.icns",
        "CFBundlePackageType": "APPL", "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleShortVersionString": version.split("-")[0].split("+")[0],
        "CFBundleVersion": version.split("-")[0].split("+")[0],
        "LSMinimumSystemVersion": "11.0", "NSHighResolutionCapable": True,
        "NSHumanReadableCopyright": "Apache License 2.0",
    }
    (contents / "Info.plist").write_bytes(plistlib.dumps(info))
    run("codesign", "--force", "--sign", "-", "--timestamp=none", app)
    run("codesign", "--verify", "--deep", "--strict", app)
    for scale, dpi in (("", 72), ("@2x", 144)):
        run("sips", "-s", "format", "tiff", "-s", "dpiWidth", dpi, "-s", "dpiHeight", dpi,
            artwork / ("background" + scale + ".png"), "--out", work / ("background" + scale + ".tiff"))
    run("tiffutil", "-cathidpicheck", work / "background.tiff", work / "background@2x.tiff",
        "-out", work / "retina.tiff")
    background = work / "retina.tiff"
    import dmgbuild
    settings = {
        "files": [str(app)], "icon": str(icon),
        "background": str(background), "format": "UDZO", "filesystem": "HFS+",
        "window_rect": ((100, 100), (720, 540)), "icon_size": 96, "text_size": 14,
        "icon_locations": {APP: (360, 190)}, "default_view": "icon-view",
        "show_toolbar": False, "show_status_bar": False, "show_tab_view": False,
        "show_pathbar": False, "show_sidebar": False, "show_icon_preview": False,
        "include_icon_view_settings": True, "include_list_view_settings": False,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    # Exceptions are fatal. There is deliberately no plain-image fallback.
    dmgbuild.build_dmg(str(output), "Dutchman Export " + version, settings=settings)
    run("hdiutil", "verify", output)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("archive", "artwork", "output", "work"):
        p.add_argument("--" + name, type=Path, required=True)
    p.add_argument("--version", required=True)
    build(**vars(p.parse_args()))
