#!/usr/bin/env python3
"""Offline smoke checks; the placeholder executable is never run."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pack = load('package')
release = load('release-notes')


class Packaging(unittest.TestCase):
    def test_archives(self):
        (ROOT / '.lane').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT / '.lane') as directory:
            work = Path(directory)
            binary = work / 'exporter'
            binary.write_bytes(b'packaging fixture')
            for os_name in ('linux', 'macos', 'windows'):
                archive = pack.package(ROOT, binary, '0.1.0-preview.1', os_name, work)
                prefix = archive.stem + '/'
                with zipfile.ZipFile(archive) as z:
                    executable = prefix + 'bin/dutchman-export-fusion' + ('.exe' if os_name == 'windows' else '')
                    self.assertEqual(z.read(executable), binary.read_bytes())
                    self.assertTrue(z.getinfo(executable).external_attr >> 16 & 0o111)
                    self.assertTrue(z.getinfo(prefix + 'Install.command').external_attr >> 16 & 0o111)
                    for script in ('Install.command', 'Install.bat'):
                        self.assertEqual(z.read(prefix + script), (ROOT / 'scripts' / script).read_bytes())
                    for file in ('README.md', 'LICENSE', 'model-schema/model.schema.json',
                                 'DutchmanExport/DutchmanExport.py',
                                 'DutchmanExport/DutchmanExport.manifest',
                                 'DutchmanExport/extract/model.py'):
                        self.assertIn(prefix + file, z.namelist())
                    self.assertFalse(any('__pycache__' in n or n.endswith('.pyc') for n in z.namelist()))
            with self.assertRaises(ValueError):
                pack.package(ROOT, binary, '../escape', 'linux', work)
            with self.assertRaises(ValueError):
                pack.package(ROOT, work / 'missing', '0.1.0', 'linux', work)

    def test_notes(self):
        (ROOT / '.lane').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT / '.lane') as directory:
            root = Path(directory)
            (root / 'CHANGELOG.md').write_text('## Unreleased\n\nfuture\n\n## [0.1.0] - 2026-01-01\n\nversion notes\n\n## 0.0.1\nold\n')
            self.assertEqual(release.notes(root, 'v0.1.0'), 'version notes')
            (root / 'release-notes').mkdir()
            (root / 'release-notes/v0.1.0.md').write_text('custom notes\n')
            self.assertEqual(release.notes(root, 'v0.1.0'), 'custom notes')
            with self.assertRaises(ValueError):
                release.notes(root, 'v0.2.0')
            with self.assertRaises(ValueError):
                release.notes(root, '../escape')


if __name__ == '__main__':
    unittest.main()
