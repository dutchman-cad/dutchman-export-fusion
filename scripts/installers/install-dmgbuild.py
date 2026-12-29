#!/usr/bin/env python3
"""Install only checksum-pinned packaging tools. Never resolve unpinned dependencies."""
import json
from pathlib import Path
import re
import subprocess
import sys

root = Path(__file__).resolve().parent
lock = json.loads((root / "dmgbuild-lock.json").read_text())
requirements = []
for package, pin in lock.items():
    hashes = pin["sha256"]
    if not hashes or any(not re.fullmatch(r"[0-9a-f]{64}", digest) for digest in hashes):
        sys.exit(f"Missing reviewed SHA256 pins for {package} {pin['version']}; see docs/installers.md.")
    requirements.append(f"{package}=={pin['version']} " + " ".join("--hash=sha256:" + h for h in hashes))
work = root.parents[1] / ".lane"
work.mkdir(exist_ok=True)
path = work / "dmgbuild-requirements.txt"
path.write_text("\n".join(requirements) + "\n")
subprocess.run([sys.executable, "-m", "pip", "install", "--require-hashes", "--only-binary=:all:",
                "--no-deps", "-r", str(path)], check=True)
