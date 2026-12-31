# Release notes

Describe the changes in this preview here.

**Install.** Start Fusion once, then close it. Download and unzip the archive for your
system. Double-click **Install.command** on Mac or **Install.bat** on Windows.
The installer replaces an earlier add-in and keeps the result window open.

If macOS says "Install.command" Not Opened, open **System Settings > Privacy & Security**, choose **Open Anyway** for Install.command, then double-click it again. If macOS asks whether Terminal may access files in your Downloads folder, choose **Allow**. If the window says macOS did not let Terminal read the folder, move the unzipped folder into your home folder and double-click Install.command there, or turn on **Downloads Folder** for Terminal in **System Settings > Privacy & Security > Files & Folders**. If Windows shows **Open File - Security Warning** for Install.bat, choose **Run**. Or run from the unzipped folder in a terminal:

- Windows (PowerShell): `.\bin\dutchman-export-fusion.exe install-addin`
- Mac (Terminal): `bash Install.command`

In Fusion, open **Utilities > Add-Ins**, select **DutchmanExport**, and turn on **Run**.
