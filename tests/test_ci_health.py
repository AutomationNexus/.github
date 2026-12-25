"""ci-health.yml: the weekly table has a row for every repo and warns about a missing board intake."""

from __future__ import annotations

import re
import subprocess
import unittest

from workflow_python import load, run_step

REPOS = load("ci-health.yml")["env"]["REPOS"].split(",")
AT = "2026-12-24T10:00:00Z"


def health(runs: dict[str, str], runner_group: str = "default", no_intake: str = ""):
    """`runs`: the workflow file of the one run a repo has."""

    def gh(args):
        repo, path = re.match(r"repos/AutomationNexus/([^/]+)/(.*)", args[-1]).groups()
        if path.startswith("contents/"):
            expected = "self-add-to-project.yml" if repo == ".github" else "add-to-project.yml"
            if repo == no_intake or path != f"contents/.github/workflows/{expected}":
                raise subprocess.CalledProcessError(1, "gh")
            return {}
        if "/jobs" in path:
            return {"jobs": [{"name": "job", "started_at": AT, "runner_name": "r", "runner_group_name": runner_group}]}
        if repo not in runs:
            return {"workflow_runs": []}
        run = {
            "id": 5, "name": "n", "path": f".github/workflows/{runs[repo]}", "event": "pull_request", "status": "completed",
            "conclusion": "success", "created_at": AT, "run_started_at": AT, "updated_at": "2026-12-24T10:06:00Z",
        }  # fmt: skip
        return {"workflow_runs": [run]}

    return run_step("ci-health.yml", "Build digest", gh, BOT_TOKEN="t")


class Health(unittest.TestCase):
    def test_every_repo_has_a_row(self):
        result = health({".github": "self-ci.yml", "Memberarr": "ci.yml"})
        self.assertEqual(0, result.code, result.log)
        for repo in REPOS:
            self.assertIn(f"\n| {repo} | {1 if repo in ('.github', 'Memberarr') else 0} |", result.summary)
        self.assertNotIn("warning", result.summary)

    def test_a_privileged_job_on_a_hosted_runner_is_red_only_in_a_private_repo(self):
        self.assertEqual(1, health({"Proxmox_Systems": "release.yml"}, "GitHub Actions").code)
        self.assertEqual(0, health({"Proxmox_Systems": "release.yml"}).code)
        for repo in (".github", "MediaRefinery", "StackHull"):
            self.assertEqual(0, health({repo: "release.yml"}, "GitHub Actions").code)

    def test_a_repo_without_board_intake_is_named_and_not_red(self):
        result = health({}, no_intake="Topology")
        self.assertEqual(0, result.code, result.log)
        self.assertEqual(1, result.summary.count("- warning: "))
        self.assertIn("- warning: Topology: could not find add-to-project.yml", result.summary)


if __name__ == "__main__":
    unittest.main()
