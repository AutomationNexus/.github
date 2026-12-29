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
import sys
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
GIT = shutil.which("git")
RELEASE_WORKFLOWS = ("release-docker.yml", "release-pypi.yml", "release-tag.yml")
# Contexts a dispatcher or tag pusher controls, and anything carrying the resolved tag.
# Inside a `run:` script they must arrive through env, never as ${{ }} text (which is
# pasted into the script before bash parses it).
UNTRUSTED_IN_RUN = re.compile(
    r"\$\{\{[^}]*(tag_name|github\.(ref|ref_name|head_ref|event_name)\b|github\.event\.|env\.IMAGE_TAG)"
)
GOOD = "v1.2.3"
# ${IFS} instead of a space keeps a payload a valid git ref name, so only the script's own
# check can stop it (git refuses a space by itself).
INJECTIONS = (
    "v1$(touch${IFS}PWNED)",
    "v1;touch${IFS}PWNED",
    "v1`touch${IFS}PWNED`",
    "v1$(touch PWNED)",
    "v1.2.3\nevent_kind=noop",
    "-v1",
    "",
)


def resolve_step(workflow: dict) -> dict:
    for job in workflow["jobs"].values():
        for step in job.get("steps") or []:
            if step.get("id") == "resolve":
                return step
    raise AssertionError("no step with id: resolve")


def run_steps() -> list[tuple[str, str, str, str]]:
    """(file, job, step, run) for every step of every shared and template release workflow."""
    files = [WORKFLOWS / n for n in RELEASE_WORKFLOWS] + sorted(ROOT.glob("templates/*/.github/workflows/release.yml"))
    found = []
    for path in files:
        with path.open(encoding="utf-8") as fh:
            workflow = yaml.safe_load(fh)
        for job_id, job in workflow["jobs"].items():
            for i, step in enumerate(job.get("steps") or []):
                found.append((str(path.relative_to(ROOT)), job_id, str(step.get("name", i)), str(step.get("run", ""))))
    return found


def git(*args: str, cwd: Path, env: dict) -> str:
    return subprocess.run([GIT, *args], cwd=cwd, env=env, capture_output=True, text=True, check=True).stdout


class ResolveHarness:
    """Runs a workflow's real Resolve tag script in bash, the way the runner does."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        gitconfig = self.tmp / "gitconfig"
        gitconfig.write_text("")
        # The main-push branch calls python3; point it at this interpreter on any OS.
        shim_dir = self.tmp / "bin"
        shim_dir.mkdir()
        shim = shim_dir / "python3"
        with shim.open("w", newline="\n") as fh:
            fh.write(f'#!/bin/sh\nexec "{Path(sys.executable).as_posix()}" "$@"\n')
        shim.chmod(0o755)
        self.env = {
            **os.environ,
            "PATH": f"{shim_dir}{os.pathsep}{os.environ.get('PATH', '')}",
            "GIT_CONFIG_GLOBAL": str(gitconfig),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.invalid",
            "HEAD_COMMIT_MESSAGE": "release",
            "VERSION_FILE": "VERSION",
        }

    def resolve(self, workflow: str, cwd: Path, **env: str) -> tuple[int, dict, str]:
        out = self.tmp / "github_output"
        out.write_text("")
        run = subprocess.run(
            [BASH, "-s"],
            input=resolve_step(load(workflow))["run"].encode(),
            cwd=cwd,
            env={**self.env, "GITHUB_OUTPUT": str(out), **env},
            capture_output=True,
            check=False,
        )
        lines = out.read_text().splitlines()
        outputs = dict(line.split("=", 1) for line in lines if "=" in line)
        self.assertEqual(len(outputs), len(lines), f"unparseable output: {lines!r}")
        self.assertFalse(any(self.tmp.rglob("PWNED")), "payload executed")
        return run.returncode, outputs, (run.stdout + run.stderr).decode(errors="replace")

    def assert_resolves(self, result: tuple[int, dict, str], kind: str) -> None:
        rc, outputs, log = result
        self.assertEqual((rc, outputs), (0, {"tag_name": GOOD, "event_kind": kind}), log)

    def assert_rejected(self, result: tuple[int, dict, str]) -> None:
        rc, outputs, _ = result
        self.assertNotEqual(rc, 0)
        self.assertEqual(outputs, {})


@unittest.skipUnless(BASH, "bash is required")
class ResolveScriptEvents(ResolveHarness, unittest.TestCase):
    def test_dispatch(self) -> None:
        for name in RELEASE_WORKFLOWS:
            for tag in (GOOD, *INJECTIONS):
                with self.subTest(workflow=name, tag=tag):
                    result = self.resolve(name, self.tmp, EVENT_NAME="workflow_dispatch", DISPATCH_TAG=tag)
                    if tag == GOOD:
                        self.assert_resolves(result, "dispatch")
                    else:
                        self.assert_rejected(result)

    def test_tag_push(self) -> None:
        for name in RELEASE_WORKFLOWS:
            for tag in (GOOD, *INJECTIONS):
                with self.subTest(workflow=name, tag=tag):
                    result = self.resolve(
                        name, self.tmp, EVENT_NAME="push", TRIGGER_REF=f"refs/tags/{tag}", REF_NAME=tag
                    )
                    if tag == GOOD:
                        self.assert_resolves(result, "tag_push")
                    else:
                        self.assert_rejected(result)

    def test_unsupported_trigger_fails(self) -> None:
        for name in RELEASE_WORKFLOWS:
            with self.subTest(workflow=name):
                self.assert_rejected(self.resolve(name, self.tmp, EVENT_NAME="push", TRIGGER_REF="refs/heads/dev"))


@unittest.skipUnless(BASH and GIT, "bash and git are required")
class ResolveScriptMainPush(ResolveHarness, unittest.TestCase):
    """Main push: the tag comes from pyproject.toml / VERSION and is created and pushed."""

    def main_push(
        self,
        name: str,
        version: str,
        existing_tag: str | None = None,
        later_push: tuple[str, str] | None = None,
    ) -> tuple[tuple[int, dict, str], str]:
        """`later_push` = subjects of a merge commit after the tag and of the commit it merged."""
        base = Path(tempfile.mkdtemp(dir=self.tmp))
        origin, work = base / "origin.git", base / "work"
        git("init", "-q", "--bare", str(origin), cwd=base, env=self.env)
        git("init", "-q", "-b", "main", str(work), cwd=base, env=self.env)
        (work / "pyproject.toml").write_text(f'[project]\nname = "x"\nversion = "{version}"\n', encoding="utf-8")
        (work / "VERSION").write_text(version + "\n", encoding="utf-8")
        git("add", "-A", cwd=work, env=self.env)
        git("commit", "-q", "-m", "init", cwd=work, env=self.env)
        git("remote", "add", "origin", str(origin), cwd=work, env=self.env)
        git("push", "-q", "origin", "main", cwd=work, env=self.env)
        if existing_tag:
            git("tag", "-a", existing_tag, "-m", "old", cwd=work, env=self.env)
            git("push", "-q", "origin", existing_tag, cwd=work, env=self.env)
        if later_push:
            merge, merged = later_push
            git("checkout", "-q", "-b", "side", cwd=work, env=self.env)
            git("commit", "-q", "--allow-empty", "-m", merged, cwd=work, env=self.env)
            git("checkout", "-q", "main", cwd=work, env=self.env)
            git("merge", "-q", "--no-ff", "-m", merge, "side", cwd=work, env=self.env)
        result = self.resolve(
            name,
            work,
            EVENT_NAME="push",
            TRIGGER_REF="refs/heads/main",
            REF_NAME="main",
            GITHUB_SHA=git("rev-parse", "HEAD", cwd=work, env=self.env).strip(),
        )
        return result, git("ls-remote", "--tags", str(origin), cwd=work, env=self.env)

    def test_new_version_is_tagged_and_pushed(self) -> None:
        for name in RELEASE_WORKFLOWS:
            with self.subTest(workflow=name):
                result, remote_tags = self.main_push(name, "1.2.3")
                self.assert_resolves(result, "main_push")
                self.assertIn(f"refs/tags/{GOOD}", remote_tags)

    def test_tag_of_this_commit_completes_the_release(self) -> None:
        for name in RELEASE_WORKFLOWS:
            with self.subTest(workflow=name):
                result, _ = self.main_push(name, "1.2.3", existing_tag=GOOD)
                self.assert_resolves(result, "main_push")

    def test_version_of_another_commit_fails(self) -> None:
        promote = "Merge pull request #9 from o/sync/publish-main-promote-7-1-1"
        for name in RELEASE_WORKFLOWS:
            for later_push in (
                (promote, "chore(promote): reconcile dev onto main, bump version to 1.2.3"),
                ("Merge pull request #9 from o/hotfix", "fix: something"),
            ):
                with self.subTest(workflow=name, later_push=later_push):
                    result, _ = self.main_push(name, "1.2.3", existing_tag=GOOD, later_push=later_push)
                    self.assert_rejected(result)
                    self.assertIn("::error title=Version used twice::v1.2.3", result[2])

    def test_promote_without_a_bump_only_warns(self) -> None:
        # pypi and tag report noop (nothing to release); docker builds the existing tag.
        for name in RELEASE_WORKFLOWS:
            for later_push in (
                ("Merge pull request #9 from o/sync/publish-main-promote-7-1-1", "chore(promote): reconcile dev onto main"),
                ("Merge pull request #9 from o/dev", "feat: something"),
            ):
                with self.subTest(workflow=name, later_push=later_push):
                    result, _ = self.main_push(name, "1.2.3", existing_tag=GOOD, later_push=later_push)
                    self.assert_resolves(result, "main_push" if name == "release-docker.yml" else "noop")
                    self.assertIn("::warning title=No new version::v1.2.3", result[2])

    def test_unsafe_version_fails_before_anything_is_pushed(self) -> None:
        for name in RELEASE_WORKFLOWS:
            for version in ("1.2.3$(touch${IFS}PWNED)", "1.2.3;touch${IFS}PWNED"):
                with self.subTest(workflow=name, version=version):
                    result, remote_tags = self.main_push(name, version)
                    self.assert_rejected(result)
                    self.assertEqual(remote_tags.strip(), "")


class ReleaseScriptsTakeUntrustedValuesThroughEnv(unittest.TestCase):
    def test_no_untrusted_expression_inside_run(self) -> None:
        steps = run_steps()
        self.assertGreater(len(steps), 10)
        for path, job_id, step, script in steps:
            with self.subTest(workflow=path, job=job_id, step=step):
                self.assertIsNone(UNTRUSTED_IN_RUN.search(script))


if __name__ == "__main__":
    unittest.main()
