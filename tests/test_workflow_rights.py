"""The rights of the promote and of the auto-revert: what they use, and no more.

A missing right stops every release of the org, so these are exact lists. A called
workflow must not ask for more than its caller gives: raising the promote's own
`permissions` needs a change in every caller first.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))

from workflow_script import ROOT, load, step  # noqa: E402

RANK = {"none": 0, "read": 1, "write": 2}


def token_rights(workflow: str, job: str, name: str) -> dict[str, str]:
    given = step(workflow, job, name)["with"]
    return {k.removeprefix("permission-"): v for k, v in given.items() if k.startswith("permission-")}


class WorkflowRightsTests(unittest.TestCase):
    def test_promote_token(self) -> None:
        self.assertEqual(
            token_rights("promote-dev-to-main.yml", "promote", "Mint CI-Bot token"),
            {"actions": "read", "contents": "write", "pull-requests": "write", "workflows": "write"},
        )

    def test_auto_revert_token(self) -> None:
        self.assertEqual(
            token_rights("ci.yml", "auto-revert", "Mint CI-Bot token"),
            {"contents": "write", "workflows": "write"},
        )

    def test_promote_itself_only_reads(self) -> None:
        workflow = load("promote-dev-to-main.yml")
        self.assertEqual(workflow["permissions"], {"actions": "read", "contents": "read"})
        self.assertNotIn("permissions", workflow["jobs"]["promote"])

    def test_callers_give_at_least_what_the_promote_asks_for(self) -> None:
        asked = load("promote-dev-to-main.yml")["permissions"]
        callers = sorted(ROOT.glob("templates/*/.github/workflows/promote-dev-to-main.yml"))
        self.assertTrue(callers)
        for path in callers:
            given = yaml.safe_load(path.read_text(encoding="utf-8"))["permissions"]
            for right, level in asked.items():
                with self.subTest(caller=path.parts[-4], right=right):
                    self.assertGreaterEqual(RANK[given.get(right, "none")], RANK[level])


if __name__ == "__main__":
    unittest.main()
