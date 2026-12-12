#!/usr/bin/env python3
"""Extract a release archive and check its installer and command-line program."""
import argparse
import json
from pathlib import Path
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_install(root, app_dir, result):
    installed = app_dir / "DutchmanExport"
    require(result.get("installed") is True, "installer did not report installed: true")
    require(isinstance(result.get("path"), str), "installer did not report a path")
    require(Path(result["path"]).resolve() == installed.resolve(), "wrong installed path")
    source = root / "addin"
    manifest = json.loads((installed / "DutchmanExport.manifest").read_text(encoding="utf-8"))
    expected = json.loads((source / "DutchmanExport.manifest").read_text(encoding="utf-8"))
    for field, value in expected.items():
        require(field in manifest and type(manifest[field]) is type(value)
                and manifest[field] == value, f"manifest field mismatch: {field}")
    require((installed / "DutchmanExport.py").is_file(), "missing add-in entry point")
    for path in source.rglob("*"):
        if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
            target = installed / path.relative_to(source)
            require(target.is_file(), f"missing installed file: {target}")
            require(target.read_bytes() == path.read_bytes(), f"installed file differs: {target}")


def check_archive(archive, scratch, root=ROOT):
    scratch = scratch.resolve()
    scratch.mkdir(parents=True, exist_ok=False)
    unpacked = scratch / "unpacked"
    with zipfile.ZipFile(archive) as package:
        package.extractall(unpacked)
    folders = list(unpacked.iterdir())
    require(len(folders) == 1 and folders[0].is_dir(), "expected one package folder")
    binary = folders[0] / "bin" / "dutchman-export-fusion"
    if not binary.is_file():
        binary = binary.with_suffix(".exe")
    require(binary.is_file(), "missing packaged executable")
    binary.chmod(binary.stat().st_mode | 0o111)

    def run(*args):
        return subprocess.run([str(binary), *map(str, args)], cwd=scratch,
                              check=True, capture_output=True, text=True)

    app_dir = scratch / "scratch AddIns"
    result = json.loads(run("install-addin", "--app-dir", app_dir, "--json").stdout)
    check_install(root, app_dir, result)
    run("info")
    run("validate", "--help")
    output = scratch / "box.solidcraft.json"
    run("emit", root / "tests/models/box.json", "--output", output)
    # The golden tests compare parsed JSON with numbers normalized (1 and 1.0 are equal), not bytes.
    emitted = json.loads(output.read_text(encoding="utf-8"))
    golden = json.loads((root / "tests/golden/box.solidcraft.json").read_text(encoding="utf-8"))
    require(emitted == golden, "emitted box script differs from the golden")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--scratch", required=True, type=Path)
    args = parser.parse_args()
    check_archive(args.archive, args.scratch)
    print("Packaged install, manifest, files, commands, and golden output passed")
