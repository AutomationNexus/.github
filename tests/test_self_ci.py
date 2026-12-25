"""This repo's own CI must check the shared ci.yml of the commit under review."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"


def load(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


class SelfCiTests(unittest.TestCase):
    def test_runs_the_shared_ci_of_this_commit(self) -> None:
        self.assertEqual(load("self-ci.yml")["jobs"]["ci"]["uses"], "./.github/workflows/ci.yml")

    def test_required_checks_exist_and_include_the_tests(self) -> None:
        ruleset = json.loads((ROOT / "rulesets" / "protect-master.json").read_text(encoding="utf-8"))
        rule = next(r for r in ruleset["rules"] if r["type"] == "required_status_checks")
        contexts = {c["context"] for c in rule["parameters"]["required_status_checks"]}
        self.assertIn("ci / test", contexts)
        reported = set()
        for caller, shared in (("self-ci.yml", "ci.yml"), ("self-semgrep.yml", "semgrep.yml")):
            for job in load(caller)["jobs"]:
                reported |= {f"{job} / {j.get('name', key)}" for key, j in load(shared)["jobs"].items()}
        # A required check that no job reports would block every pull request.
        self.assertLessEqual(contexts, reported)


if __name__ == "__main__":
    unittest.main()
