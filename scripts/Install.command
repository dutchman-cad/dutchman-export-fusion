#!/bin/bash
# Finder may start this script with a different working directory.
cd -- "$(dirname -- "$0")" || exit 1
# Never change the unzipped download folder: macOS may not let Terminal write in Downloads.
# Run a copy of the program from a private temporary folder instead. `cat` copies only the
# bytes, so the copy has no download mark and macOS lets it run.
status=0
stage=$(mktemp -d "${TMPDIR:-/tmp}/dutchman-export-fusion.XXXXXX") || stage=""
if [ -z "$stage" ]; then
    echo "Could not make a temporary folder for the installer. Free some disk space and try again."
    status=1
elif ! cat ./bin/dutchman-export-fusion > "$stage/dutchman-export-fusion" || ! chmod 755 "$stage/dutchman-export-fusion"; then
    echo "macOS did not let Terminal read this folder. Either move the unzipped folder into your"
    echo "home folder (not Downloads, Desktop or Documents) and double-click Install.command there,"
    echo "or open System Settings > Privacy & Security > Files & Folders, turn on Downloads Folder"
    echo "for Terminal, and double-click Install.command again."
    status=2
else
    "$stage/dutchman-export-fusion" install-addin
    status=$?
fi
if [ -n "$stage" ]; then
    rm -rf -- "$stage"
fi
if [ "$status" -eq 0 ]; then
    # The program wrote the add-in, so it should carry no download mark. Clear one anyway,
    # on the installed copy only, and carry on if macOS refuses.
    addin="$HOME/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns/DutchmanExport"
    if [ -d "$addin" ] && ! xattr -dr com.apple.quarantine "$addin" 2> /dev/null; then
        echo "Note: could not clear the download mark on the installed add-in. If Fusion can't start it, run: xattr -dr com.apple.quarantine \"$addin\""
    fi
elif [ "$status" -ne 2 ]; then
    echo "Installation failed. Close Fusion and try again, or use the terminal steps in README.md."
fi
read -r -p "Press Return to close this window."
exit "$status"
