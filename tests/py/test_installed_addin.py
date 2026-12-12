"""Installer checks against a fake installed folder; no Fusion or Rust required."""
import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("check_installed", ROOT / "scripts/check-installed-addin.py")
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)


class InstalledAddinTests(unittest.TestCase):
    def setUp(self):
        scratch = ROOT / ".lane"
        scratch.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(self.temp.cleanup)
        self.app_dir = Path(self.temp.name) / "scratch AddIns"
        self.installed = self.app_dir / "DutchmanExport"
        shutil.copytree(ROOT / "addin", self.installed,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        self.result = {"installed": True, "path": str(self.installed)}

    def check(self):
        checker.check_install(ROOT, self.app_dir, self.result)

    def test_valid_install(self):
        self.check()

    def test_bad_result(self):
        for result in ({"installed": False}, {"installed": 1},
                       {"installed": True}, {"installed": True, "path": str(self.app_dir)}):
            with self.subTest(result=result), self.assertRaises(ValueError):
                checker.check_install(ROOT, self.app_dir, result)

    def test_manifest_fields(self):
        path = self.installed / "DutchmanExport.manifest"
        original = json.loads(path.read_text())
        for field in original:
            with self.subTest(field=field):
                changed = original.copy()
                del changed[field]
                path.write_text(json.dumps(changed))
                with self.assertRaises(ValueError):
                    self.check()
        changed = dict(original, version="999.0.0")
        path.write_text(json.dumps(changed))
        with self.assertRaises(ValueError):
            self.check()
        path.write_text("not json")
        with self.assertRaises(ValueError):
            self.check()

    def test_missing_files(self):
        for path in sorted(self.installed.rglob("*")):
            if path.is_file():
                data = path.read_bytes()
                path.unlink()
                with self.subTest(file=path.name), self.assertRaises((ValueError, OSError)):
                    self.check()
                path.write_bytes(data)

    def test_changed_file(self):
        (self.installed / "DutchmanExport.py").write_text("# incomplete")
        with self.assertRaises(ValueError):
            self.check()
