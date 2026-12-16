# Release notes

Describe the changes in this preview here.

**Install.** Start Fusion once, then close it. Download and unzip the archive for your
system. Double-click **Install.command** on Mac or **Install.bat** on Windows.
The installer replaces an earlier add-in and keeps the result window open.

If macOS says it can't check Install.command, Control-click it, choose **Open**, then **Open** again. Or run from the unzipped folder in a terminal:

- Windows (PowerShell): `.\bin\dutchman-export-fusion.exe install-addin`
- Mac (Terminal): `xattr -dr com.apple.quarantine . && ./bin/dutchman-export-fusion install-addin`

In Fusion, open **Utilities > Add-Ins**, select **DutchmanExport**, and press **Run**.
