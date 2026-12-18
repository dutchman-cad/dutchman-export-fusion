#!/bin/bash
# Finder may start this script with a different working directory.
cd -- "$(dirname -- "$0")" || exit 1
status=0
if xattr -dr com.apple.quarantine .; then
    ./bin/dutchman-export-fusion install-addin
    status=$?
else
    echo "Could not clear the download mark. Check folder permissions and try again."
    status=1
fi
if [ "$status" -ne 0 ]; then
    echo "Installation failed. Close Fusion and try again, or use the terminal steps in README.md."
fi
read -r -p "Press Return to close this window."
exit "$status"
