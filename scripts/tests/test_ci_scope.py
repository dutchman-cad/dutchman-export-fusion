"""Which CI jobs a pull request runs, and what stops a release."""

import importlib.util
import os
from pathlib import Path
import unittest
from unittest import mock


def load(name: str):
    path = Path(__file__).resolve().parents[1] / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


scope = load("ci-scope")
release = load("require-green-main")


class Scope(unittest.TestCase):
    def full(self, files="src/a.rs", diff="", labels="", event="pull_request"):
        answers = {"gh": labels, "--name-only": files, "--function-context": diff}

        def out(*command):
            return answers["gh" if command[0] == "gh" else command[2]]

        env = {"GITHUB_EVENT_NAME": event, "GITHUB_REPOSITORY": "o/r", "PR": "1"}
        with mock.patch.dict(os.environ, env), mock.patch.object(scope, "out", out):
            return scope.everything()

    def test_an_ordinary_pull_request_runs_the_short_list(self):
        self.assertFalse(self.full(diff="+    let a = 1;"))
        self.assertFalse(self.full(diff="+#[cfg(test)]"))

    def test_main_runs_everything(self):
        self.assertTrue(self.full(event="push"))
        self.assertTrue(self.full(event="workflow_dispatch"))

    def test_the_label_runs_everything(self):
        self.assertTrue(self.full(labels="bug\nfull-ci\n"))
        self.assertFalse(self.full(labels="not-full-ci\n"))

    def test_platform_code_runs_everything(self):
        for line in ("+#[cfg(windows)]", " #[cfg(not(unix))]", "+use std::os::unix::fs::PermissionsExt;", '-    let name = "a.exe";'):
            self.assertTrue(self.full(diff=line), line)

    def test_build_and_ci_files_run_everything(self):
        for name in ("Cargo.lock", "crates/a/Cargo.toml", ".github/workflows/ci.yml"):
            self.assertTrue(self.full(files=name), name)

    def test_an_unreadable_change_runs_everything(self):
        env = {"GITHUB_EVENT_NAME": "pull_request", "GITHUB_REPOSITORY": "o/r", "PR": "1"}
        with mock.patch.dict(os.environ, env), mock.patch.object(scope, "out", side_effect=OSError):
            self.assertTrue(scope.everything())


class Release(unittest.TestCase):
    green_run = {"status": "completed", "conclusion": "success", "html_url": "u"}

    def test_a_green_run_passes(self):
        self.assertIsNone(release.problem([self.green_run], [{"name": "test", "conclusion": "success"}]))

    def test_only_full_runs_count(self):
        main = {"event": "push", "head_branch": "main"}
        by_hand = {"event": "workflow_dispatch", "head_branch": "preview-2"}
        short = {"event": "pull_request", "head_branch": "main"}
        self.assertEqual(release.full([short, by_hand, main]), [by_hand, main])

    def test_anything_else_stops_the_release(self):
        green = [{"name": "test", "conclusion": "success"}]
        red = [*green, {"name": "windows", "conclusion": "failure"}]
        self.assertIn("never ran", release.problem([], []))
        self.assertIn("still queued", release.problem([{**self.green_run, "status": "queued"}], green))
        self.assertIn("windows", release.problem([self.green_run], red))
        self.assertIn("cancelled", release.problem([{**self.green_run, "conclusion": "cancelled"}], green))


if __name__ == "__main__":
    unittest.main()
