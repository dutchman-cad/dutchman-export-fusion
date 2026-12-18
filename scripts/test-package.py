#!/usr/bin/env python3
"""Offline smoke checks; the placeholder executable is never run."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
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

    @unittest.skipIf(shutil.which('bash') is None or os.name == 'nt', 'needs bash')
    def test_install_command_leaves_the_download_folder_alone(self):
        (ROOT / '.lane').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT / '.lane') as directory:
            work = Path(directory)
            package = work / 'package'
            (package / 'bin').mkdir(parents=True)
            shutil.copy(ROOT / 'scripts' / 'Install.command', package / 'Install.command')
            home = work / 'home'
            addin = home / 'Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns/DutchmanExport'
            # A stand-in program: records where it ran from and "installs" the add-in.
            program = package / 'bin' / 'dutchman-export-fusion'
            program.write_text('#!/bin/bash\nmkdir -p "%s"\necho "$0" > "$HOME/ran-from"\necho Installed.\n' % addin)
            program.chmod(0o755)
            # macOS refusing to change the download mark: every xattr call fails.
            tools = work / 'tools'
            tools.mkdir()
            (tools / 'xattr').write_text('#!/bin/sh\necho "xattr: [Errno 1] Operation not permitted" >&2\nexit 1\n')
            (tools / 'xattr').chmod(0o755)
            stage = work / 'tmp'
            stage.mkdir()
            # The download folder is read-only, like Downloads when Terminal may not write there.
            for path in (package / 'bin', package):
                path.chmod(0o555)
            try:
                env = dict(os.environ, HOME=str(home), TMPDIR=str(stage),
                           PATH=str(tools) + os.pathsep + os.environ.get('PATH', ''))
                run = subprocess.run(['bash', str(package / 'Install.command')], env=env,
                                     stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
            finally:
                for path in (package, package / 'bin'):
                    path.chmod(0o755)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn('Installed.', run.stdout)
            self.assertIn('could not clear the download mark on the installed add-in', run.stdout)
            self.assertNotIn('Installation failed', run.stdout)
            self.assertTrue(addin.is_dir())
            ran_from = Path((home / 'ran-from').read_text().strip())
            self.assertNotEqual(ran_from.parent, package / 'bin')
            self.assertEqual(sorted(p.name for p in package.rglob('*')), ['Install.command', 'bin', 'dutchman-export-fusion'])
            self.assertEqual(list(stage.iterdir()), [])
            # macOS not letting Terminal read the folder: say what to do instead.
            if os.geteuid() != 0:
                program.chmod(0o000)
                try:
                    run = subprocess.run(['bash', str(package / 'Install.command')], env=env,
                                         stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
                finally:
                    program.chmod(0o755)
                self.assertEqual(run.returncode, 1)
                self.assertIn('move the unzipped folder into your', run.stdout)
                self.assertIn('Installation failed', run.stdout)
                self.assertEqual(list(stage.iterdir()), [])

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
