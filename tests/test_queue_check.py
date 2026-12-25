"""queue-check.yml: red when a job in a private repo finds no runner."""

from __future__ import annotations

import datetime
import re
import subprocess
import unittest

from workflow_python import load, run_step

WORKFLOW = "queue-check.yml"
REPOS = load(WORKFLOW)["env"]["REPOS"].split(",")


def ago(minutes: float) -> str:
    at = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=minutes)
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


def job(status: str, created: float, ended: float | None = None, conclusion: str | None = None, runner: str = "") -> dict:
    return {
        "status": status,
        "conclusion": conclusion,
        "created_at": ago(created),
        "completed_at": None if ended is None else ago(ended),
        "runner_name": runner,
    }


def check(status: str = "", jobs: list[dict] | None = None, started: float = 0, updated: float = 0, broken: str = ""):
    """Memberarr has one run in the given state, the other repos have none."""
    run = {
        "id": 42,
        "status": status,
        "path": ".github/workflows/ci.yml",
        "run_started_at": ago(started),
        "updated_at": ago(updated),
    }

    def gh(args):
        assert args[0] == "api" and len(args) == 2, args
        repo, path = re.fullmatch(r"repos/AutomationNexus/([^/]+)/actions/(.*)", args[1]).groups()
        if repo == broken:
            raise subprocess.CalledProcessError(1, "gh")
        if path.startswith("runs/42/jobs"):
            return {"jobs": jobs or []}
        asked = re.match(r"runs\?status=(\w+)", path).group(1)
        return {"workflow_runs": [run] if repo == "Memberarr" and asked == status else []}

    return run_step(WORKFLOW, "Look for jobs without a runner", gh, GH_TOKEN="t")


class QueueCheck(unittest.TestCase):
    def assert_red(self, result, text: str) -> None:
        self.assertEqual(1, result.code, result.log)
        self.assertRegex(result.log, rf"::error title=[^:]+::Memberarr: run 42 \(ci\.yml\) {text}")
        self.assertIn("https://github.com/AutomationNexus/Memberarr/actions/runs/42", result.summary)

    def assert_green(self, result) -> None:
        self.assertEqual(0, result.code, result.log)
        self.assertNotIn("::error", result.log)

    def test_quiet_day_names_every_repo(self):
        result = check()
        self.assert_green(result)
        for repo in REPOS:
            self.assertIn(f"- {repo}: no run(s) without a runner", result.summary)

    def test_a_job_that_waits_longer_than_an_hour(self):
        self.assert_red(check("queued", [job("queued", 75)]), "waits for a runner since 75 minutes")
        self.assert_green(check("queued", [job("queued", 55)]))

    def test_one_job_waits_while_another_had_a_runner(self):
        jobs = [job("completed", 200, 190, "success", "r"), job("queued", 90)]
        self.assert_red(check("in_progress", jobs), "waits for a runner since 90 minutes")
        self.assert_green(check("in_progress", [job("in_progress", 200, runner="r"), job("queued", 5)]))

    def test_a_queued_run_that_has_no_jobs_yet(self):
        self.assert_red(check("queued", started=80), "waits for a runner since 80 minutes")

    def test_cancelled_without_a_runner(self):
        jobs = [job("completed", 1500, 60, "cancelled")]
        self.assert_red(check("cancelled", jobs, updated=60), "was cancelled after 1440 minutes without a runner")
        self.assert_green(check("cancelled", jobs, updated=25 * 60))

    def test_cancelled_for_another_reason(self):
        self.assert_green(check("cancelled", [job("completed", 63, 60, "cancelled")], updated=60))
        self.assert_green(check("cancelled", [job("completed", 120, 60, "cancelled", "r")], updated=60))
        self.assert_green(check("cancelled", [job("completed", 120, 60, "skipped")], updated=60))
        self.assert_green(check("cancelled", [], updated=60))

    def test_a_repo_that_cannot_be_read_is_red_and_the_others_are_still_checked(self):
        result = check("queued", [job("queued", 75)], broken="Uploadarr")
        self.assert_red(result, "waits")
        self.assertIn("Uploadarr: could not read the runs", result.summary)


if __name__ == "__main__":
    unittest.main()
