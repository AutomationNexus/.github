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

import os
import re
import shutil
import subprocess
import tempfile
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


# Full path: a bare "bash" lets Windows CreateProcess pick System32's WSL bash, which
# does not pass the environment through.
BASH = shutil.which("bash")
RELEASE_WORKFLOWS = ("release-docker.yml", "release-pypi.yml", "release-tag.yml")
# Contexts a dispatcher or tag pusher controls. Inside a `run:` script they must arrive
# through env, never as ${{ }} text (which is pasted into the script before bash parses it).
UNTRUSTED_IN_RUN = re.compile(
    r"\$\{\{\s*(inputs\.tag_name|github\.(ref|ref_name|head_ref|event_name)|github\.event\.|needs\.[\w-]+\.outputs\.tag_name)"
)


def resolve_step(workflow: dict) -> dict:
    for job in workflow["jobs"].values():
        for step in job.get("steps") or []:
            if step.get("id") == "resolve":
                return step
    raise AssertionError("no step with id: resolve")


class ReleaseScriptsTakeUntrustedValuesThroughEnv(unittest.TestCase):
    def test_no_untrusted_expression_inside_run(self) -> None:
        for name in RELEASE_WORKFLOWS:
            for job_id, job in load(name)["jobs"].items():
                for i, step in enumerate(job.get("steps") or []):
                    with self.subTest(workflow=name, job=job_id, step=step.get("name", i)):
                        self.assertIsNone(UNTRUSTED_IN_RUN.search(str(step.get("run", ""))))

    @unittest.skipUnless(BASH, "bash not available")
    def test_resolve_script_rejects_injection_and_accepts_a_normal_tag(self) -> None:
        for name in RELEASE_WORKFLOWS:
            script = resolve_step(load(name))["run"]
            for tag, ok in (("v1.2.3", True), ('v1$(touch PWNED)', False), ("v1;touch PWNED", False)):
                with self.subTest(workflow=name, tag=tag), tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
                    out = Path(tmp) / "out"
                    out.touch()
                    env = {
                        **os.environ,
                        "EVENT_NAME": "workflow_dispatch",
                        "GIT_REF": "refs/heads/dev",
                        "REF_NAME": "dev",
                        "DISPATCH_TAG": tag,
                        "GITHUB_OUTPUT": str(out),
                    }
                    run = subprocess.run(
                        [BASH, "-s"], input=script.encode(), cwd=tmp, env=env, capture_output=True, check=False
                    )
                    self.assertFalse((Path(tmp) / "PWNED").exists(), "payload executed")
                    if ok:
                        self.assertEqual(run.returncode, 0, (run.stdout + run.stderr).decode(errors="replace"))
                        self.assertIn(f"tag_name={tag}", out.read_text())
                    else:
                        self.assertNotEqual(run.returncode, 0)
                        self.assertNotIn("tag_name=", out.read_text())


if __name__ == "__main__":
    unittest.main()
