#!/usr/bin/env python3
"""Package a built exporter using only the Python standard library (no network)."""
import argparse
from pathlib import Path
import re
import stat
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def package(root, binary, version, os_name, output):
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.-]+)?", version):
        raise ValueError("expected a version such as 0.1.0 or 0.1.0-preview.1")
    if os_name not in ("linux", "windows", "macos"):
        raise ValueError("unsupported OS")
    if not binary.is_file() or binary.stat().st_size == 0:
        raise ValueError("a nonempty built executable is required")
    name = f"dutchman-export-fusion-{version}-{os_name}"
    files = [(binary, "bin/dutchman-export-fusion" + (".exe" if os_name == "windows" else ""))]
    files += [(root / "scripts" / script, script) for script in ("Install.command", "Install.bat")]
    files += [(root / name, name) for name in ("README.md", "LICENSE", "model-schema/model.schema.json")]
    files += [(p, "DutchmanExport/" + p.relative_to(root / "addin").as_posix())
              for p in sorted((root / "addin").rglob("*"))
              if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"]
    output.mkdir(parents=True, exist_ok=True)
    archive = output / (name + ".zip")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        for source, relative in files:
            info = zipfile.ZipInfo(f"{name}/{relative}")
            info.compress_type = zipfile.ZIP_DEFLATED
            mode = 0o755 if source == binary or relative == "Install.command" else 0o644
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | mode) << 16
            z.writestr(info, source.read_bytes())
    return archive


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--os", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(package(ROOT, args.binary, args.version, args.os, args.output))
