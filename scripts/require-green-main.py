#!/usr/bin/env python3
"""Stop a release whose commit has no completely green full CI run."""

import json
import os
import subprocess
import sys


def full(runs: list[dict]) -> list[dict]:
    """The runs that ran every job: a push to main, or CI started by hand on any branch."""
    return [
        run for run in runs
        if run["event"] == "workflow_dispatch" or (run["event"] == "push" and run["head_branch"] == "main")
    ]


def problem(runs: list[dict], jobs: list[dict]) -> str | None:
    """Why this commit may not be released, or None. `jobs` are those of the newest run."""
    if not runs:
        return "the full CI never ran for this commit; on a release branch, start it with: gh workflow run ci.yml --ref <branch>"
    run = runs[0]
    if run["status"] != "completed":
        return f"the full CI is still {run['status']}: {run['html_url']}"
    # A job may fail without failing the run, so the jobs are read too.
    red = [job["name"] for job in jobs if job["conclusion"] != "success"]
    if run["conclusion"] != "success" or red:
        return f"the full CI is not green ({', '.join(red) or run['conclusion']}): {run['html_url']}"
    return None


def api(path: str) -> dict:
    repository = os.environ["GITHUB_REPOSITORY"]
    command = ["gh", "api", f"repos/{repository}/actions/{path}"]
    return json.loads(subprocess.run(command, check=True, capture_output=True, text=True).stdout)


def main() -> None:
    commit = os.environ["GITHUB_SHA"]
    query = f"workflows/ci.yml/runs?head_sha={commit}&per_page=100"
    runs = full(api(query)["workflow_runs"])
    jobs = api(f"runs/{runs[0]['id']}/jobs?filter=latest&per_page=100")["jobs"] if runs else []
    why = problem(runs, jobs)
    if why:
        sys.exit(f"{why}\nFinish or rerun it, then rerun this release.")
    print(f"The full CI is green for {commit}.")


if __name__ == "__main__":
    main()
