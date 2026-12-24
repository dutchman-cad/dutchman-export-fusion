#!/usr/bin/env python3
"""Pack the runner, check.py, and the README for someone without a clone: make_zip.py runner.zip"""
from pathlib import Path
import sys
import zipfile

HERE = Path(__file__).resolve().parent
FILES = ("README.md", "check.py", "DutchmanRunner/DutchmanRunner.py", "DutchmanRunner/build.py",
         "DutchmanRunner/DutchmanRunner.manifest")


def pack(target):
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as out:
        for name in FILES:  # one fixed date, so the same files make the same zip
            out.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), (HERE / name).read_bytes(), zipfile.ZIP_DEFLATED)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    pack(sys.argv[1])
