# The add-in in Fusion

After installation, restart Fusion: the add-in loads on startup by default. To use
it immediately, open **Utilities > Add-Ins** and run **DutchmanExport** once.
Fusion keeps its own **Run on Startup** setting for each add-in, also after an update. Earlier versions had it off, so
the first time you run this version by hand it asks once whether to start with Fusion from now on. It never asks
again, and never changes the setting without your **Yes**.
The same panel has **Export to SolidCraft...**, **About Dutchman Export...**, and **Time Limit...**.

When SolidCraft refuses a step, the add-in reads that part again to keep its other steps editable. For a large
design it stops doing so after 30 minutes, or after three times as long as the first check took. The export then
names the steps that it didn't try. **Time Limit...** has the setting **No time limit**, which is off at first.
Turn it on to give a large design all the time it needs. **Cancel** in the progress window still keeps the
result there is.

About shows the installed version from the manifest, the Apache-2.0 license,
the project page, and what leaves this computer. Designs are never sent. By
default, a background thread asks GitHub for the newest release at most once a
day, with a three-second network timeout. It sends only the fixed add-in name;
GitHub also receives the connection's IP address. No design data, file paths,
installed version, or user identifiers are included in the request.

Choose **No** at the question in About to switch the daily check off (or back
on). **Yes**, **Cancel**, and Esc leave it as it is. The preference, the time limit, and a small cached answer live in
`dutchman-export-fusion/new-version.json` beside your other application settings:
under `%APPDATA%` on Windows, `~/Library/Application Support` on macOS, or
`$XDG_CONFIG_HOME` (otherwise `~/.config`) elsewhere. Updating the add-in does
not replace this file; uninstalling through Installed apps removes it. A failed request counts toward the daily limit too.

When a cached answer names a newer final release, the export summary
shows it beside the installed one, with how to update. So does About. Choose **Yes** at **Open the release
page?** to open it in your browser. If you installed through Dutchman, update
there; otherwise download from the release page. An unavailable answer or a
prerelease produces no notice. After an export the question comes once for each
version; About always asks it. The export never waits for the answer; a reply
that arrives after its summary appears is available in About or the next export.

If a required add-in file is missing or the add-in cannot find Fusion's panel,
the startup message explains how to reinstall. If the
export program is missing, the export still saves the model. It says how to
restore the program.
