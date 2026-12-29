"""auto-merge.yml's decision for the check runs of a pull request head."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from workflow_script import TOOLS, WorkflowScriptCase, load, step  # noqa: E402

CI = ".github/workflows/ci.yml"
SEMGREP = ".github/workflows/semgrep.yml"


def run_of(path: str, conclusion: str | None, number: int = 1) -> dict:
    status = "completed" if conclusion else "in_progress"
    return {"name": path, "path": path, "status": status, "conclusion": conclusion, "run_number": number}


@unittest.skipUnless(TOOLS, "bash, git and jq are required")
class AutoMergeGateTests(WorkflowScriptCase):
    def evaluate(self, *runs: dict) -> tuple[int, dict[str, str], str]:
        (self.tmp / "runs.json").write_text(json.dumps(runs), encoding="utf-8")
        self.shim("gh", f'cat "{(self.tmp / "runs.json").as_posix()}"')
        return self.run_script(
            step("auto-merge.yml", "enable", "Evaluate PR checks")["run"],
            self.tmp,
            REPO="o/r",
            PR="1",
            PR_SHA="abc",
            TRIGGER_SHA_INPUT="",
            EVENT_PR_SHA="",
            EVENT_RUN_SHA="abc",
            GATE_PATHS=json.dumps([CI, SEMGREP]),
        )

    def test_green_runs_merge(self) -> None:
        rc, outputs, log = self.evaluate(run_of(CI, "success"), run_of(SEMGREP, "success"))
        self.assertEqual((rc, outputs), (0, {"merge": "true"}), log)

    def test_cancelled_run_neither_fails_nor_merges(self) -> None:
        for runs in (
            [run_of(CI, "cancelled"), run_of(SEMGREP, "success")],
            [run_of(CI, "success"), run_of(SEMGREP, "cancelled")],
            [run_of(CI, "success", 1), run_of(CI, "cancelled", 2)],
        ):
            with self.subTest(runs=runs):
                rc, outputs, log = self.evaluate(*runs)
                self.assertEqual((rc, outputs), (0, {}), log)

    def test_newer_green_run_after_a_cancelled_one_merges(self) -> None:
        rc, outputs, log = self.evaluate(
            run_of(CI, "success", 5), run_of(CI, "cancelled", 4), run_of(SEMGREP, "success")
        )
        self.assertEqual((rc, outputs), (0, {"merge": "true"}), log)

    def test_newer_pending_run_after_a_cancelled_one_waits(self) -> None:
        rc, outputs, log = self.evaluate(run_of(CI, None, 5), run_of(CI, "cancelled", 4))
        self.assertEqual((rc, outputs), (0, {}), log)

    def test_failed_run_is_red_even_next_to_a_cancelled_one(self) -> None:
        for other in ("success", "cancelled"):
            with self.subTest(other=other):
                rc, outputs, log = self.evaluate(run_of(CI, "failure"), run_of(SEMGREP, other))
                self.assertNotEqual(rc, 0, log)
                self.assertEqual(outputs, {})


class DocsDeployTests(unittest.TestCase):
    def test_deploy_reads_the_result_of_the_pages_check(self) -> None:
        steps = load("docs.yml")["jobs"]["deploy"]["steps"]
        deploy = next(s for s in steps if str(s.get("uses", "")).startswith("actions/deploy-pages@"))
        self.assertEqual(deploy["if"], "steps.pages_check.outputs.enabled == 'true'")
        self.assertIn("pages_check", [s.get("id") for s in steps[: steps.index(deploy)]])


if __name__ == "__main__":
    unittest.main()
