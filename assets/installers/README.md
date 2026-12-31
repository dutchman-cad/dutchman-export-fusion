# Installer artwork

All sources are SVG and licensed under the repository's Apache-2.0 license.
`icon.svg` is Dutchman's application icon with an export arrow. The other drawings use the same ink
(`#0E1A24`), teal (`#1F7A6A`), amber (`#D98E2B`), and pale ground. A fixed pale background
and dark lettering remain readable in either system appearance.

Run `python3 scripts/installers/artwork.py .lane/artwork` with librsvg (`rsvg-convert`), ImageMagick, and the Liberation fonts installed. It makes:

- `background.png` (720 × 540) and `background@2x.png` (1440 × 1080), from `background.svg`.
- `wizard.bmp` (164 × 314), `wizard-small.bmp` (55 × 55), and their `@2x` forms, from the matching SVG sources.
- `icon-*.png` and `installer.ico`, from `icon.svg`. The Mac build makes `installer.icns` from the PNGs with `iconutil`.

The Mac build combines the background PNGs into a TIFF at 72 and 144 DPI. Keep the app icon center
at (360, 190) synchronized with `scripts/installers/macos.py` and `check.py`. The visible app label
has space below the icon and above the first-open instructions. Generated files stay in `.lane/`.
