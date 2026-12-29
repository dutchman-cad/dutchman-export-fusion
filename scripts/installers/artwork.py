#!/usr/bin/env python3
"""Render the SVG sources with librsvg; ImageMagick only turns the wizard pictures into BMP."""
import argparse
import os
from pathlib import Path
import shutil
import struct
import subprocess

ROOT = Path(__file__).resolve().parents[2]


def render(output):
    output.mkdir(parents=True, exist_ok=True)
    convert = shutil.which("magick") or (shutil.which("convert") if os.name != "nt" else None)
    rsvg = shutil.which("rsvg-convert")
    if not convert or not rsvg:
        raise RuntimeError("rsvg-convert and ImageMagick are required to render installer artwork")

    def image(source, width, height, name):
        subprocess.run([rsvg, "-w", str(width), "-h", str(height), "-o", str(output / name),
                        str(ROOT / "assets/installers" / source)], check=True)

    for scale, mark in ((1, ""), (2, "@2x")):
        image("background.svg", 720 * scale, 500 * scale, f"background{mark}.png")
        for name, width, height in (("wizard", 164, 314), ("wizard-small", 55, 55)):
            image(name + ".svg", width * scale, height * scale, f"{name}{mark}.png")
            # Explicit BMP3 format avoids alpha/compression variants that Inno cannot load.
            subprocess.run([convert, str(output / f"{name}{mark}.png"), "-background", "white", "-alpha", "remove",
                            "-alpha", "off", "BMP3:" + str(output / f"{name}{mark}.bmp")], check=True)
    pngs = []
    for size in (16, 32, 64, 128, 256, 512, 1024):
        name = f"icon-{size}.png"
        image("icon.svg", size, size, name)
        pngs.append((size, output / name))
    # Modern ICO and ICNS both support PNG entries. Keep every generated format traceable to SVG.
    entries = [(size, path.read_bytes()) for size, path in pngs if size <= 256]
    offset = 6 + 16 * len(entries)
    ico = bytearray(struct.pack("<HHH", 0, 1, len(entries)))
    for size, data in entries:
        ico.extend(struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset))
        offset += len(data)
    ico.extend(b"".join(data for _, data in entries))
    (output / "installer.ico").write_bytes(ico)
    types = {16: b"icp4", 32: b"icp5", 64: b"icp6", 128: b"ic07", 256: b"ic08", 512: b"ic09", 1024: b"ic10"}
    chunks = b"".join(types[size] + struct.pack(">I", len(path.read_bytes()) + 8) + path.read_bytes()
                      for size, path in pngs)
    (output / "installer.icns").write_bytes(b"icns" + struct.pack(">I", len(chunks) + 8) + chunks)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    render(parser.parse_args().output)
