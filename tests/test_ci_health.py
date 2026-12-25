"""ci-health.yml: every repo has a row, all runs of the window count, and what could not be read is named."""

from __future__ import annotations

import re
import subprocess
import unittest

from workflow_python import load, run_step

REPOS = load("ci-health.yml")["env"]["REPOS"].split(",")
AT = "2026-12-24T10:00:00Z"


CLEAN = "No privileged job ran off ARC in the window."


def health(
    runs: dict[str, str | list[str]], runner_group: str = "default", no_intake: str = "", broken: str = "", hidden_jobs: int = 0
):
    """`runs`: the workflow files of the runs a repo has, newest first. `broken`: a path that cannot be read."""

    def gh(args):
        repo, path = re.match(r"repos/AutomationNexus/([^/]+)/(.*)", args[-1]).groups()
        if broken and re.search(broken, f"{repo}/{path}"):
            raise subprocess.CalledProcessError(1, "gh")
        files = runs.get(repo, [])
        files = [files] if isinstance(files, str) else files
        names = sorted({"ci.yml", "release.yml", "lint.yml", *files})
        if path.startswith("contents/"):
            expected = "self-add-to-project.yml" if repo == ".github" else "add-to-project.yml"
            if repo == no_intake or path != f"contents/.github/workflows/{expected}":
                raise subprocess.CalledProcessError(1, "gh")
            return {}
        if "/jobs" in path:
            job = {"name": "job", "started_at": AT, "runner_name": "r", "runner_group_name": runner_group}
            return {"total_count": 1 + hidden_jobs, "jobs": [job]}
        if path.startswith("actions/workflows?"):
            listed = [{"id": n, "path": f".github/workflows/{name}"} for n, name in enumerate(names)]
            return {"total_count": len(listed), "workflows": listed}
        of_workflow, page = re.fullmatch(r"actions/(?:workflows/(\d+)/)?runs\?per_page=100&page=(\d+)&created=.*", path).groups()
        found = [
            {
                "id": n, "name": "n", "path": f".github/workflows/{name}", "event": "pull_request", "status": "completed",
                "conclusion": "success", "created_at": AT, "run_started_at": AT, "updated_at": "2026-12-24T10:06:00Z",
            }
            for n, name in enumerate(files) if of_workflow is None or name == names[int(of_workflow)]
        ]  # fmt: skip
        first = (int(page) - 1) * 100
        shown = found[first : first + 100] if first < 1000 else []  # the API gives no more than 1000
        return {"total_count": len(found), "workflow_runs": shown}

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

    def test_a_privileged_run_behind_many_other_runs_is_found(self):
        result = health({"Memberarr": ["lint.yml"] * 1300 + ["release.yml"]}, "GitHub Actions")
        self.assertEqual(1, result.code)
        self.assertIn("- Memberarr | n | run 1300 | job `job`", result.summary)

    def test_all_pr_runs_of_the_window_count(self):
        result = health({"Memberarr": ["lint.yml", "ci.yml"] * 250})
        self.assertIn("\n| Memberarr | 250 | 250 |", result.summary)

    def test_a_clean_result_needs_all_reads(self):
        self.assertIn(CLEAN, health({"Memberarr": "release.yml"}).summary)
        self.assertNotIn("Not read in full", health({"Memberarr": "release.yml"}).summary)
        releases = {"Memberarr": ["release.yml"] * 201}
        for reason, code, result in (
            ("only 200 of 201 runs were checked", 0, health(releases)),
            ("the runs of release.yml are cut off at 1000", 0, health({"Memberarr": ["release.yml"] * 1001})),
            ("the jobs of run 0 could not be read", 0, health({"Memberarr": "release.yml"}, broken="Memberarr/.*/0/jobs")),
            ("the jobs of run 0 are cut off at 1", 0, health({"Memberarr": "release.yml"}, hidden_jobs=1)),
            ("the runs of release.yml could not be read", 1, health({}, broken="Memberarr/actions/workflows/2/runs")),
            ("the list of workflows could not be read", 1, health({}, broken=r"Memberarr/actions/workflows\?")),
        ):
            with self.subTest(reason):
                self.assertEqual(code, result.code, result.log)
                self.assertNotIn(CLEAN, result.summary)
                self.assertRegex(result.summary, f"- Memberarr, privileged jobs: .*{reason}")
                self.assertRegex(result.summary, r"\n\| Memberarr \|.*\| at least 0 \| 0 \|")
                self.assertRegex(result.summary, r"\n\| Topology \| 0 \|")

    def test_pr_runs_that_cannot_be_read_are_no_good_result(self):
        result = health({}, broken="Memberarr/actions/workflows/0/runs")
        self.assertEqual(1, result.code)
        self.assertIn("- Memberarr, PR runs: the runs of ci.yml could not be read", result.summary)
        self.assertIn("\n| Memberarr | at least 0 |", result.summary)
        self.assertNotIn("All repos at or under", result.summary)
        self.assertIn(CLEAN, result.summary)

    def test_a_repo_without_board_intake_is_named_and_not_red(self):
        result = health({}, no_intake="Topology")
        self.assertEqual(0, result.code, result.log)
        self.assertEqual(1, result.summary.count("- warning: "))
        self.assertIn("- warning: Topology: could not find add-to-project.yml", result.summary)


if __name__ == "__main__":
    unittest.main()
