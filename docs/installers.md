# Building the release installers

The release workflow keeps the three zip names and contents layout. The desktop app can continue
selecting `-windows.zip` or `-macos.zip` and verifying `SHA256SUMS`. Two extra assets are released:
`dutchman-export-fusion-<version>-windows-setup.exe` and
`dutchman-export-fusion-<version>-macos.dmg`. Pull requests build and check the same set without publishing.

Both installers invoke the embedded program's `install-addin` command. That command stages a complete
copy, replaces the earlier folder, and restores the earlier copy if the swap fails. The wrappers
check for Fusion's API folder before installing; they do not start, stop, or automate Fusion.

## Windows

The workflow uses Inno Setup 6 from the runner image, without downloading another compiler.
The Inno Setup License permits free use, including commercial use; compiled installers
may be distributed without royalties. Its source and license are at
https://github.com/jrsoftware/issrc (not bundled into the add-in). The compiler version is printed
in the build log. No added action or installer download uses a moving tag.

The wizard runs as the current user, hides the helper's console, and writes the payload only to
`%APPDATA%\Autodesk\Autodesk Fusion 360\API\AddIns\DutchmanExport`.
Its own icon, installation record, and uninstaller live in
`%LOCALAPPDATA%\DutchmanExportInstaller`. The Installed apps entry has the publisher, release
version, icon, and an estimated size including the payload. Uninstall uses the saved payload path,
removes this add-in only, and lets the installer engine remove its own support files and entry.
Fusion is never closed. A running-process check prompts before continuing. When Dutchman or the zip
updates the add-in later, the add-in corrects the version in that entry at its next start.

For CI only, `/PROFILE=<absolute scratch folder>` redirects both the Roaming payload and Local
support directories. The check never substitutes a real Fusion profile. It checks a missing profile,
a fresh installation against the zip's files, an upgrade of its own copy, an upgrade of a copy from the zip,
and uninstalling. Another add-in must stay as it was. The Installed apps
entry belongs to the disposable runner account.

## Mac

The exporter is built for both processors and combined with `lipo`, then signed ad hoc before it is
put in the zip. The image uses that same program. Its only visible item is
**Install Dutchman Export.app**, a universal native dialog app, also signed ad hoc. Its helper is
in `Contents/Helpers`; the dialog runs that helper, and reports its result. The image
layout is made with dmgbuild (BSD license). It needs no Finder, and a missing layout fails the build.
The job verifies the image with `hdiutil verify`, then mounts it. It checks the
icon's place, the background, the signatures, and both architectures. Last, it runs the app with
`--app-dir` against a scratch AddIns folder. That entry point runs the same installation
code without dialogs. Both fresh installation and replacement must match the zip byte for byte.

The window uses a combined 1x/2x background, a volume icon, and a versioned volume name. The
background gives the first-open steps: **System Settings > Privacy & Security > Open Anyway**,
authenticate, and confirm **Open Anyway**.
See [Install](../README.md#install) for the user-facing instructions.

### Pinned tools

`scripts/installers/install-dmgbuild.py` installs dmgbuild (BSD license), ds-store, and mac-alias (both MIT)
into a virtual environment of the build. The exact versions and SHA256 sums of their wheels are in
[scripts/installers/dmgbuild-lock.json](../scripts/installers/dmgbuild-lock.json); pip refuses any other
file and resolves nothing else. For a newer version, download the wheel from the package index and read
its license. Check what it requires, then record its checksum.

## Artwork and review evidence

The SVG sources in [assets/installers](../assets/installers/README.md) generate PNG, ICO, ICNS, and
BMP files during the build; no generated artwork is checked in. `scripts/installers/artwork.py`
renders them with librsvg and ImageMagick. The icon source is reused under Apache-2.0 from the desktop app's
icon, supplied by the same project owner; the wizard and background use its ink, teal, and amber.

Installer checks and screenshots are saved as `installer-report-windows` and
`installer-report-macos`. The Windows job attempts the welcome, license, ready, installing, and
finished pages. The installing page may finish before the screenshot is taken; inspect its picture.
The Mac job attempts a picture of the Finder window in light and in dark mode. Runners without a usable desktop or capture
permission record the reason in `screenshots.txt`; screenshots are review evidence, not a replacement
for payload checks. Screen appearance, first-open behavior, and prompts still need manual review on
Windows and current macOS. A failed packaging or layout check is fatal even when capture is unavailable.

After all platform checks, `scripts/check-release-set.py --assets DIR --version VERSION
--write-checksums` requires exactly three zips, one setup executable, and one disk image and writes
all five hashes. The publish job checks that set again. Without `--assets`, the script still checks
the existing model fixtures.
