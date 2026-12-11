"""release-docker.yml floating image tags (#115) and the release body (#116).

#115: every Build & Push used to push `latest` and the major tag, so a dispatch rebuild
of an older tag moved both back onto the older image. Now Prepare's Resolve floating
tags step decides, from every vX.Y.Z tag in the repository, whether this release is the
newest overall (`latest`) and the newest in its major (the bare major tag), and Build &
Push applies each only then. The release tag itself is always pushed.

#116: the release body listed a literal `v{major}`. It now lists the tags Build & Push
actually pushed.

The step scripts are run as the runner runs them: extracted from the workflow YAML and
fed to bash, with git fixtures for the tags.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "release-docker.yml"
# Full path: a bare "bash" lets Windows CreateProcess pick System32's WSL bash, which
# does not pass the environment through.
BASH = shutil.which("bash")
GIT = shutil.which("git")
IMAGE = "ghcr.io/example/app"

# Tags that are not exactly vX.Y.Z: never compared, never newest.
ODD_TAGS = (
    "v9.0.0-rc1",
    "v9.0.0rc1",
    "v9.0",
    "v09.0.0",
    "v9.0.0.0",
    "9.0.0",
    "release-9.0.0",
    "vnext",
    "v9.0.0+build",
)


def load() -> dict:
    with WORKFLOW.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def step(job: str, *, step_id: str | None = None, name: str | None = None) -> dict:
    for s in load()["jobs"][job]["steps"]:
        if (step_id and s.get("id") == step_id) or (name and s.get("name") == name):
            return s
    raise AssertionError(f"no step {step_id or name!r} in job {job}")


def meta_tags(tag: str, *, latest: bool, major: bool) -> str:
    """The `tags` output metadata-action produces for the workflow's tag lines."""
    refs = [f"{IMAGE}:{tag}"]
    if major:
        refs.append(f"{IMAGE}:{tag[1:].split('.')[0]}")
    if latest:
        refs.append(f"{IMAGE}:latest")
    return "\n".join(refs)


class Harness:
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        gitconfig = self.tmp / "gitconfig"
        gitconfig.write_text("")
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
        }

    def run_script(self, script: str, cwd: Path, **env: str) -> tuple[int, dict, str]:
        out = self.tmp / "github_output"
        out.write_text("")
        run = subprocess.run(
            [BASH, "-s"],
            input=script.encode(),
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


@unittest.skipUnless(BASH and GIT, "bash and git are required")
class ResolveFloatingTags(Harness, unittest.TestCase):
    """Prepare's Resolve floating tags step against real git tags."""

    def repo(self, tags: tuple[str, ...]) -> Path:
        work = Path(tempfile.mkdtemp(dir=self.tmp))
        subprocess.run([GIT, "init", "-q", str(work)], env=self.env, check=True)
        (work / "f").write_text("x")
        subprocess.run([GIT, "add", "f"], cwd=work, env=self.env, check=True)
        subprocess.run([GIT, "commit", "-q", "-m", "init"], cwd=work, env=self.env, check=True)
        for tag in tags:
            subprocess.run([GIT, "tag", tag], cwd=work, env=self.env, check=True)
        return work

    def floating(self, release: str, tags: tuple[str, ...]) -> tuple[bool, bool]:
        rc, outputs, log = self.run_script(step("prepare", step_id="floating")["run"], self.repo(tags), TAG=release)
        self.assertEqual(rc, 0, log)
        self.assertEqual(set(outputs), {"float_latest", "float_major"}, log)
        self.assertTrue(set(outputs.values()) <= {"true", "false"}, outputs)
        return outputs["float_latest"] == "true", outputs["float_major"] == "true"

    def test_newest_release_moves_both(self) -> None:
        self.assertEqual(self.floating("v0.2.7", ("v0.1.0", "v0.2.6", "v0.2.7")), (True, True))

    def test_first_release_moves_both(self) -> None:
        self.assertEqual(self.floating("v0.0.1", ("v0.0.1",)), (True, True))
        # Not tagged locally yet: the release still counts as itself.
        self.assertEqual(self.floating("v1.0.0", ()), (True, True))

    def test_older_rebuild_moves_neither(self) -> None:
        self.assertEqual(self.floating("v0.2.3", ("v0.2.3", "v0.2.7")), (False, False))

    def test_patch_to_older_major_moves_only_its_major(self) -> None:
        self.assertEqual(self.floating("v1.4.1", ("v1.4.0", "v1.4.1", "v2.0.0")), (False, True))

    def test_older_rebuild_in_older_major_moves_neither(self) -> None:
        self.assertEqual(self.floating("v1.4.0", ("v1.4.0", "v1.5.0", "v2.0.0")), (False, False))

    def test_compares_numerically_not_lexically(self) -> None:
        tags = ("v0.9.0", "v0.10.0", "v0.99.0", "v0.100.0")
        self.assertEqual(self.floating("v0.100.0", tags), (True, True))
        self.assertEqual(self.floating("v0.99.0", tags), (False, False))
        self.assertEqual(self.floating("v0.9.0", tags), (False, False))
        self.assertEqual(self.floating("v10.0.0", ("v9.9.9", "v10.0.0")), (True, True))

    def test_odd_tags_are_ignored(self) -> None:
        self.assertEqual(self.floating("v0.2.7", ("v0.2.7", *ODD_TAGS)), (True, True))

    def test_odd_release_tag_moves_neither(self) -> None:
        for release in ("v0.3.0-rc1", "v0.3.0rc1", "v01.0.0", "nightly", "v1.2.3+build"):
            with self.subTest(release=release):
                self.assertEqual(self.floating(release, ("v0.2.7", release)), (False, False))

    def test_hostile_tag_is_data_not_code(self) -> None:
        # Resolve tag rejects these first; the step must still not execute them.
        for release in ("v1$(touch PWNED)", "v1`touch PWNED`", "v1;touch PWNED", "v1.2.3\nfloat_latest=true"):
            with self.subTest(release=release):
                self.assertEqual(self.floating(release, ("v0.2.7",)), (False, False))

    def test_step_reads_the_tag_through_env(self) -> None:
        s = step("prepare", step_id="floating")
        self.assertEqual((s.get("env") or {}).get("TAG"), "${{ steps.resolve.outputs.tag_name }}")
        self.assertNotIn("${{", s["run"])


@unittest.skipUnless(BASH, "bash is required")
class CheckImageTags(Harness, unittest.TestCase):
    """Build & Push refuses to push tags that disagree with the floating decision."""

    def check(self, tag: str, latest: str, major: str, produced: str) -> int:
        rc, _, _ = self.run_script(
            step("build-and-push", name="Check the image tags")["run"],
            self.tmp,
            TAG=tag,
            FLOAT_LATEST=latest,
            FLOAT_MAJOR=major,
            META_TAGS=produced,
        )
        return rc

    def test_accepts_matching_tags(self) -> None:
        for latest in (True, False):
            for major in (True, False):
                with self.subTest(latest=latest, major=major):
                    produced = meta_tags("v2.3.4", latest=latest, major=major)
                    self.assertEqual(self.check("v2.3.4", str(latest).lower(), str(major).lower(), produced), 0)

    def test_rejects_unexpected_latest_or_major(self) -> None:
        self.assertNotEqual(self.check("v1.4.0", "false", "false", meta_tags("v1.4.0", latest=True, major=False)), 0)
        self.assertNotEqual(self.check("v1.4.0", "false", "false", meta_tags("v1.4.0", latest=False, major=True)), 0)
        self.assertNotEqual(self.check("v1.4.0", "false", "true", meta_tags("v1.4.0", latest=True, major=True)), 0)

    def test_rejects_missing_tags(self) -> None:
        self.assertNotEqual(self.check("v1.4.0", "true", "true", meta_tags("v1.4.0", latest=False, major=True)), 0)
        self.assertNotEqual(self.check("v1.4.0", "true", "true", f"{IMAGE}:latest\n{IMAGE}:1"), 0)

    def test_sanitized_release_tag(self) -> None:
        # metadata-action turns a '+' (not allowed in a Docker tag) into '-'.
        self.assertEqual(self.check("v1.2.3+build", "false", "false", f"{IMAGE}:v1.2.3-build"), 0)


class MetadataWiring(unittest.TestCase):
    """The metadata-action inputs that turn the decision into pushed tags."""

    def setUp(self) -> None:
        self.workflow = load()
        self.prepare = self.workflow["jobs"]["prepare"]
        self.meta = step("build-and-push", step_id="meta")["with"]
        self.lines = [line.strip() for line in self.meta["tags"].splitlines() if line.strip()]

    def test_prepare_exports_the_decision(self) -> None:
        outputs = self.prepare["outputs"]
        self.assertEqual(outputs["float_latest"], "${{ steps.floating.outputs.float_latest }}")
        self.assertEqual(outputs["float_major"], "${{ steps.floating.outputs.float_major }}")

    def test_prepare_fetches_every_tag(self) -> None:
        checkout = next(s for s in self.prepare["steps"] if str(s.get("uses", "")).startswith("actions/checkout@"))
        self.assertEqual(checkout["with"].get("fetch-depth"), 0)
        self.assertIs(checkout["with"].get("fetch-tags"), True)
        ids = [s.get("id") for s in self.prepare["steps"]]
        self.assertLess(ids.index("resolve"), ids.index("floating"))

    def test_metadata_never_adds_latest_on_its_own(self) -> None:
        # flavor latest=auto (the default) makes the semver line add `latest` by itself.
        flavor = [line.strip() for line in str(self.meta.get("flavor", "")).splitlines()]
        self.assertIn("latest=false", flavor)

    def test_tag_lines(self) -> None:
        self.assertEqual(
            self.lines,
            [
                "type=raw,value=${{ needs.prepare.outputs.tag_name }}",
                (
                    "type=semver,pattern={{major}},value=${{ needs.prepare.outputs.tag_name }},"
                    "enable=${{ needs.prepare.outputs.float_major == 'true' }}"
                ),
                "type=raw,value=latest,enable=${{ needs.prepare.outputs.float_latest == 'true' }}",
            ],
        )

    def test_tags_are_checked_before_the_push(self) -> None:
        names = [s.get("id") or s.get("name") for s in self.workflow["jobs"]["build-and-push"]["steps"]]
        self.assertLess(names.index("meta"), names.index("Check the image tags"))
        self.assertLess(names.index("Check the image tags"), names.index("build"))
        build = step("build-and-push", step_id="build")["with"]
        self.assertEqual(build["tags"], "${{ steps.meta.outputs.tags }}")

    def test_build_and_push_exports_the_pushed_tags(self) -> None:
        self.assertEqual(
            self.workflow["jobs"]["build-and-push"]["outputs"]["tags"], "${{ steps.meta.outputs.tags }}"
        )


@unittest.skipUnless(BASH, "bash is required")
class ReleaseBody(Harness, unittest.TestCase):
    """The release body names exactly the tags that were pushed (#116)."""

    def render(self, tag: str, produced: str) -> str:
        s = step("publish-release", name="Write the release body")
        self.assertEqual((s.get("env") or {}).get("IMAGE_TAGS"), "${{ needs.build-and-push.outputs.tags }}")
        rc, _, log = self.run_script(s["run"], self.tmp, TAG=tag, IMAGE_NAME="example/app", IMAGE_TAGS=produced)
        self.assertEqual(rc, 0, log)
        return (self.tmp / "release-body.md").read_text(encoding="utf-8")

    @staticmethod
    def listed(body: str) -> list[str]:
        line = next(line for line in body.splitlines() if line.startswith("**Tags:**"))
        return [part.strip().strip("`") for part in line.removeprefix("**Tags:**").split(",")]

    def test_lists_the_applied_tags(self) -> None:
        for latest in (True, False):
            for major in (True, False):
                with self.subTest(latest=latest, major=major):
                    body = self.render("v0.2.7", meta_tags("v0.2.7", latest=latest, major=major))
                    expected = ["v0.2.7"] + (["0"] if major else []) + (["latest"] if latest else [])
                    self.assertEqual(self.listed(body), expected)
                    self.assertIn("docker pull ghcr.io/example/app:v0.2.7", body)
                    self.assertEqual("latest` and the major tag follow only" in body, not latest)

    def test_never_names_a_v_prefixed_major(self) -> None:
        body = self.render("v3.1.4", meta_tags("v3.1.4", latest=True, major=True))
        self.assertNotIn("v{major}", body)
        self.assertNotIn("{", body)
        self.assertNotIn("`v3`", body)
        self.assertIn("`3`", body)
        self.assertNotIn("v{major}", WORKFLOW.read_text(encoding="utf-8"))

    def test_falls_back_to_the_release_tag(self) -> None:
        self.assertEqual(self.listed(self.render("v1.0.0", "")), ["v1.0.0"])


if __name__ == "__main__":
    unittest.main()
