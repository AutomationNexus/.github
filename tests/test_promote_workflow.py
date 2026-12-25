"""promote-dev-to-main.yml: the wait for dev's CI and the promote script itself."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from workflow_script import NODE, load, run_github_script, step  # noqa: E402

WORKFLOW = "promote-dev-to-main.yml"


class PromoteInputTests(unittest.TestCase):
    def test_wait_input_is_optional_and_keeps_five_minutes(self) -> None:
        workflow = load(WORKFLOW)
        # PyYAML (YAML 1.1) parses the bare key `on` as boolean True.
        spec = workflow[True]["workflow_call"]["inputs"]["dev-ci-wait-minutes"]
        self.assertEqual((spec["type"], spec["default"], spec["required"]), ("number", 5, False))

    def test_job_holds_both_waits(self) -> None:
        self.assertGreaterEqual(load(WORKFLOW)["jobs"]["promote"]["timeout-minutes"], 60 + 60 + 30)


@unittest.skipUnless(NODE, "node is required")
class DevCiWaitTests(unittest.TestCase):
    def wait(self, minutes: str, green_at: int = 0) -> dict:
        github = """{ rest: { actions: {
          async listRepoWorkflows() { return { data: { workflows: [{ id: 1, path: ".github/workflows/ci.yml" }] } }; },
          async listWorkflowRuns() {
            result.calls.push("runs");
            const done = result.calls.length === GREEN_AT;
            return { data: { workflow_runs: [{ id: 2, status: done ? "completed" : "in_progress", conclusion: done ? "success" : null }] } };
          } } } }""".replace("GREEN_AT", str(green_at))
        script = step(WORKFLOW, "promote", "Require green dev CI")["with"]["script"]
        return run_github_script(script, github, Path.cwd(), DEV_CI_WAIT_MINUTES=minutes)

    def test_tries_follow_the_minutes(self) -> None:
        for minutes, tries in (("5", 20), ("60", 240), ("0", 1), ("", 1)):
            with self.subTest(minutes=minutes):
                result = self.wait(minutes)
                self.assertEqual(len(result["calls"]), tries)
                self.assertEqual(len(result["failed"]), 1)
                self.assertEqual(set(result["waits"]), {15000})

    def test_goes_on_when_the_ci_gets_green(self) -> None:
        result = self.wait("60", green_at=150)
        self.assertEqual((result["failed"], len(result["calls"])), ([], 150))


if __name__ == "__main__":
    unittest.main()
