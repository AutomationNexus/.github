"""Guard the release workflows' publish gates (#95).

release-docker.yml once let Build & Push run after a failed Prepare Release Tag
(`has-validation: false`, which every Docker caller set). With no tag resolved,
checkout fell back to the triggering ref and metadata-action kept only `latest`,
so a failed release could overwrite :latest with an untagged build. These tests
keep the gates strict:

- release-docker.yml Build & Push requires a successful prepare and (with
  has-frontend) a successful frontend, never consults has-validation, and fails
  fast on an empty tag before anything is built.
- release-pypi.yml publish keeps requiring a successful prepare.
- has-validation stays declared, so callers that still pass it don't fail at startup.
"""

from __future__ import annotations

import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"


def load(name: str) -> dict:
    with (WORKFLOWS / name).open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def triggers(workflow: dict) -> dict:
    # PyYAML (YAML 1.1) parses the bare key `on` as boolean True.
    return workflow.get("on") or workflow.get(True) or {}


def condition(job: dict) -> str:
    return " ".join(str(job.get("if", "")).split())


class ReleaseDockerGate(unittest.TestCase):
    def setUp(self) -> None:
        self.workflow = load("release-docker.yml")
        self.job = self.workflow["jobs"]["build-and-push"]
        self.cond = condition(self.job)

    def test_gate_is_exactly_the_strict_one(self) -> None:
        # Exact match on purpose: any loosening of this gate must be a deliberate,
        # reviewed edit to this test too (a bypass hidden inside parentheses would
        # otherwise still contain the expected substrings).
        self.assertEqual(
            self.cond,
            "!cancelled() && needs.prepare.result == 'success' && "
            "(inputs.has-frontend == false || needs.frontend.result == 'success')",
        )

    def test_frontend_builds_the_release_tag(self) -> None:
        frontend = self.workflow["jobs"]["frontend"]
        needs = frontend.get("needs")
        self.assertIn("prepare", [needs] if isinstance(needs, str) else needs or [])
        checkout = next(s for s in frontend["steps"] if str(s.get("uses", "")).startswith("actions/checkout@"))
        self.assertEqual((checkout.get("with") or {}).get("ref"), "${{ needs.prepare.outputs.tag_name }}")

    def test_scan_runs_whenever_the_image_was_pushed(self) -> None:
        cond = condition(self.workflow["jobs"]["container-scan"])
        self.assertIn("needs.build-and-push.result == 'success'", cond)
        self.assertIn("!cancelled()", cond)

    def test_does_not_consult_has_validation(self) -> None:
        self.assertNotIn("has-validation", self.cond)

    def test_not_cancelled_rather_than_always(self) -> None:
        self.assertIn("!cancelled()", self.cond)
        self.assertNotIn("always()", self.cond)

    def test_empty_tag_guard_runs_first(self) -> None:
        first = self.job["steps"][0]
        self.assertIn("needs.prepare.outputs.tag_name", str((first.get("env") or {}).get("TAG", "")))
        self.assertIn('-z "$TAG"', first.get("run", ""))
        self.assertIn("exit 1", first.get("run", ""))

    def test_has_validation_still_declared(self) -> None:
        inputs = (triggers(self.workflow)["workflow_call"] or {}).get("inputs") or {}
        self.assertIn("has-validation", inputs)


class ReleasePypiGate(unittest.TestCase):
    def test_publish_requires_successful_prepare(self) -> None:
        cond = condition(load("release-pypi.yml")["jobs"]["publish"])
        self.assertIn("needs.prepare.result == 'success'", cond)


if __name__ == "__main__":
    unittest.main()
