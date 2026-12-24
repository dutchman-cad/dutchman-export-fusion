An export showed nothing while it ran. A large assembly takes many minutes, so it looked like a crash.

**With the button in Fusion**

- A dialog says what the export is doing: "Reading steps: part 3 of 41", "Reading shapes: part 3 of 41", "Fusion is writing the colors (this can take several minutes)", and "Writing the SolidCraft file". In a part with 25 steps or more, it counts the steps too.
- Cancel stops before the next step or part. The timeline marker, joints, and components go back to where they were, the export's own unfinished files are deleted, and a message says that nothing was exported. If something couldn't be put back, the message names it.
- Fusion can't take a click while it writes the colors or works on one long step. Cancel takes effect right after. While SolidCraft checks the steps, it takes effect when the check is done.
- When the dialog itself fails, the export goes on without it.

**With the runner**

- No dialog is shown. The same lines go to `runner.log`, with the seconds that each stage took.
- A job waits while someone exports with the button.

**Not tried yet**

Nothing was run: neither the tests, nor an export in Fusion. To check in Fusion: the dialog is drawn and takes a click on Cancel, opening and activating linked designs works while it is shown, and it closes before the messages.
