"""release-docker.yml floating image tags (#115) and the release body (#116).

#115: every Build & Push used to push `latest` and the major tag, so a dispatch rebuild
of an older tag moved both back onto the older image. Now Build & Push's Resolve
floating tags step decides, from every vX.Y.Z tag on origin (listed live, right before
the push, so a re-run after a newer release sees it), whether this release is the newest
overall (`latest`) and the newest in its major (the bare major tag), and applies each
only then. The release tag itself is always pushed.

#116: the release body listed a literal `v{major}`. It now lists the tags Build & Push
actually pushed.

The step scripts are run as the runner runs them: extracted from the workflow YAML and
fed to bash, with git fixtures (a working clone and a bare origin) for the tags.
"""

from __future__ import annotations

import os
import shutil
import subprocess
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


def meta_tags(tag: str, *, latest: bool, major: bool, extra: str = "") -> str:
    """metadata-action's `tags` output, in its order: main version (the major when that
    line is enabled, it has the higher priority), then the rest, then `latest`."""
    refs = [f"{IMAGE}:{tag}"]
    if major:
        refs.insert(0, f"{IMAGE}:{tag[1:].split('.')[0]}")
    if latest:
        refs.append(f"{IMAGE}:latest")
        if extra:
            refs.append(f"{IMAGE}:{extra}")
    return "\n".join(refs)


class Harness:
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        gitconfig = self.tmp / "gitconfig"
        gitconfig.write_text("")
        self.env = {
            **os.environ,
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
    """Build & Push's Resolve floating tags step against a clone and its bare origin."""

    def git(self, *args: str, cwd: Path) -> None:
        subprocess.run([GIT, *args], cwd=cwd, env=self.env, check=True, capture_output=True)

    def repo(self, remote_tags: tuple[str, ...], local_tags: tuple[str, ...] = ()) -> Path:
        base = Path(tempfile.mkdtemp(dir=self.tmp))
        origin, work = base / "origin.git", base / "work"
        self.git("init", "-q", "--bare", str(origin), cwd=base)
        self.git("init", "-q", str(work), cwd=base)
        (work / "f").write_text("x")
        self.git("add", "f", cwd=work)
        self.git("commit", "-q", "-m", "init", cwd=work)
        self.git("remote", "add", "origin", str(origin), cwd=work)
        for tag in remote_tags:
            self.git("tag", tag, cwd=work)
        if remote_tags:
            self.git("push", "-q", "origin", "--tags", cwd=work)
            # The clone keeps only local_tags: what a stale checkout would have seen.
            self.git("tag", "-d", *remote_tags, cwd=work)
        for tag in local_tags:
            self.git("tag", tag, cwd=work)
        return work

    def run_floating(self, release: str, work: Path, kind: str = "dispatch") -> tuple[int, dict, str]:
        return self.run_script(step("build-and-push", step_id="floating")["run"], work, TAG=release, EVENT_KIND=kind)

    def floating(self, release: str, remote_tags: tuple[str, ...], **kw: str) -> tuple[bool, bool]:
        rc, outputs, log = self.run_floating(release, self.repo(remote_tags), **kw)
        self.assertEqual(rc, 0, log)
        self.assertEqual(set(outputs), {"float_latest", "float_major"}, log)
        self.assertTrue(set(outputs.values()) <= {"true", "false"}, outputs)
        return outputs["float_latest"] == "true", outputs["float_major"] == "true"

    def test_newest_release_moves_both(self) -> None:
        self.assertEqual(self.floating("v0.2.7", ("v0.1.0", "v0.2.6", "v0.2.7")), (True, True))

    def test_first_release_moves_both(self) -> None:
        self.assertEqual(self.floating("v0.0.1", ("v0.0.1",)), (True, True))
        self.assertEqual(self.floating("v1.0.0", ()), (True, True))

    def test_older_rebuild_moves_neither(self) -> None:
        self.assertEqual(self.floating("v0.2.3", ("v0.2.3", "v0.2.7")), (False, False))

    def test_rerun_after_a_newer_release_reads_the_remote(self) -> None:
        # The clone only knows v0.2.3 (as a re-run of an older release's job would have
        # when it first ran); origin has since received v0.2.7.
        work = self.repo(("v0.2.3", "v0.2.7"), local_tags=("v0.2.3",))
        rc, outputs, log = self.run_floating("v0.2.3", work)
        self.assertEqual((rc, outputs), (0, {"float_latest": "false", "float_major": "false"}), log)

    def test_local_only_tags_do_not_count(self) -> None:
        work = self.repo(("v0.2.7",), local_tags=("v0.9.9",))
        rc, outputs, log = self.run_floating("v0.2.7", work)
        self.assertEqual((rc, outputs), (0, {"float_latest": "true", "float_major": "true"}), log)

    def test_fails_closed_when_the_remote_cannot_be_listed(self) -> None:
        work = self.repo(("v0.2.7",))
        self.git("remote", "set-url", "origin", str(self.tmp / "missing.git"), cwd=work)
        rc, outputs, log = self.run_floating("v0.2.7", work)
        self.assertNotEqual(rc, 0, log)
        self.assertEqual(outputs, {})
        self.assertIn("::error", log)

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
        self.assertEqual(self.floating("v2.0.0", ("v2.0.0", "v10.0.0")), (False, True))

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

    def test_stray_higher_tag_warns_on_a_fresh_release(self) -> None:
        tags = ("v0.2.7", "v5.0.0")
        for kind, level in (("main_push", "::warning"), ("tag_push", "::warning"), ("dispatch", "::notice")):
            with self.subTest(kind=kind):
                rc, outputs, log = self.run_floating("v0.2.7", self.repo(tags), kind=kind)
                self.assertEqual((rc, outputs["float_latest"]), (0, "false"), log)
                self.assertIn(f"{level} title=latest not moved", log)

    def test_step_reads_its_inputs_through_env(self) -> None:
        s = step("build-and-push", step_id="floating")
        self.assertEqual(
            s.get("env"),
            {"TAG": "${{ needs.prepare.outputs.tag_name }}", "EVENT_KIND": "${{ needs.prepare.outputs.event_kind }}"},
        )
        self.assertNotIn("${{", s["run"])


@unittest.skipUnless(BASH, "bash is required")
class CheckImageTags(Harness, unittest.TestCase):
    """Build & Push refuses to push tags that disagree with the floating decision."""

    def check(self, tag: str, latest: str, major: str, produced: str, extra: str = "") -> int:
        rc, _, _ = self.run_script(
            step("build-and-push", name="Check the image tags")["run"],
            self.tmp,
            TAG=tag,
            FLOAT_LATEST=latest,
            FLOAT_MAJOR=major,
            EXTRA_FLOATING_TAG=extra,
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

    def test_extra_floating_tag_goes_with_latest(self) -> None:
        moved = meta_tags("v2.3.4", latest=True, major=True, extra="stable")
        kept = meta_tags("v2.3.4", latest=False, major=True)
        self.assertEqual(self.check("v2.3.4", "true", "true", moved, extra="stable"), 0)
        self.assertEqual(self.check("v2.3.4", "false", "true", kept, extra="stable"), 0)
        # missing though latest moves; there though latest stays; there though not asked for
        self.assertNotEqual(
            self.check("v2.3.4", "true", "true", meta_tags("v2.3.4", latest=True, major=True), extra="stable"), 0
        )
        self.assertNotEqual(self.check("v2.3.4", "false", "true", f"{kept}\n{IMAGE}:stable", extra="stable"), 0)
        self.assertNotEqual(self.check("v2.3.4", "true", "true", moved), 0)

    def test_release_tag_cannot_be_the_extra_tag(self) -> None:
        self.assertNotEqual(self.check("stable", "false", "false", f"{IMAGE}:stable", extra="stable"), 0)
        self.assertEqual(self.check("stable", "false", "false", f"{IMAGE}:stable"), 0)

    def test_sanitized_release_tag(self) -> None:
        # metadata-action turns a '+' (not allowed in a Docker tag) into '-'.
        self.assertEqual(self.check("v1.2.3+build", "false", "false", f"{IMAGE}:v1.2.3-build"), 0)


class MetadataWiring(unittest.TestCase):
    """The metadata-action inputs that turn the decision into pushed tags."""

    def setUp(self) -> None:
        self.workflow = load()
        self.job = self.workflow["jobs"]["build-and-push"]
        self.meta = step("build-and-push", step_id="meta")["with"]
        self.lines = [line.strip() for line in self.meta["tags"].splitlines() if line.strip()]

    def test_decision_is_made_in_build_and_push_not_prepare(self) -> None:
        # A prepare-time decision would be reused by a re-run of Build & Push (#115).
        prepare = self.workflow["jobs"]["prepare"]
        self.assertNotIn("floating", [s.get("id") for s in prepare["steps"]])
        self.assertFalse({"float_latest", "float_major"} & set(prepare.get("outputs") or {}))
        self.assertNotIn("prepare.outputs.float_", WORKFLOW.read_text(encoding="utf-8"))

    def test_build_and_push_exports_what_it_pushed(self) -> None:
        outputs = self.job["outputs"]
        self.assertEqual(outputs["tags"], "${{ steps.meta.outputs.tags }}")
        self.assertEqual(outputs["float_latest"], "${{ steps.floating.outputs.float_latest }}")

    def test_metadata_never_adds_latest_on_its_own(self) -> None:
        # Required: metadata-action processes tag lines by priority (semver before raw),
        # so with auto the enabled semver line would add `latest` by itself — e.g. a
        # patch to an older major.
        flavor = [line.strip() for line in str(self.meta.get("flavor", "")).splitlines()]
        self.assertIn("latest=false", flavor)

    def test_tag_lines(self) -> None:
        self.assertEqual(
            self.lines,
            [
                "type=raw,value=${{ needs.prepare.outputs.tag_name }}",
                (
                    "type=semver,pattern={{major}},value=${{ needs.prepare.outputs.tag_name }},"
                    "enable=${{ steps.floating.outputs.float_major == 'true' }}"
                ),
                "type=raw,value=latest,enable=${{ steps.floating.outputs.float_latest == 'true' }}",
                (
                    "type=raw,value=${{ inputs.extra-floating-tag }},enable=${{ inputs.extra-floating-tag != '' "
                    "&& steps.floating.outputs.float_latest == 'true' }}"
                ),
            ],
        )

    def test_step_order(self) -> None:
        names = [
            "checkout" if str(s.get("uses", "")).startswith("actions/checkout@") else s.get("id") or s.get("name")
            for s in self.job["steps"]
        ]
        order = ["checkout", "floating", "meta", "Check the image tags", "build"]
        self.assertEqual([names.index(n) for n in order], sorted(names.index(n) for n in order))
        check = step("build-and-push", name="Check the image tags")["env"]
        self.assertEqual(check["FLOAT_LATEST"], "${{ steps.floating.outputs.float_latest }}")
        self.assertEqual(check["FLOAT_MAJOR"], "${{ steps.floating.outputs.float_major }}")
        self.assertEqual(check["EXTRA_FLOATING_TAG"], "${{ inputs.extra-floating-tag }}")
        build = step("build-and-push", step_id="build")["with"]
        self.assertEqual(build["tags"], "${{ steps.meta.outputs.tags }}")

    def test_release_latest_badge_follows_float_latest(self) -> None:
        gh_release = next(
            s
            for s in self.workflow["jobs"]["publish-release"]["steps"]
            if str(s.get("uses", "")).startswith("softprops/action-gh-release@")
        )
        self.assertEqual(
            gh_release["with"].get("make_latest"),
            "${{ needs.build-and-push.outputs.float_latest == 'true' && 'true' || 'false' }}",
        )


@unittest.skipUnless(BASH, "bash is required")
class BuildInputs(Harness, unittest.TestCase):
    """build-network, extra-floating-tag and build-timeout-minutes."""

    def accepts(self, network: str = "", extra: str = "") -> bool:
        script = step("prepare", name="Check the build inputs")["run"]
        self.assertNotIn("${{", script)
        rc, _, log = self.run_script(script, self.tmp, BUILD_NETWORK=network, EXTRA_FLOATING_TAG=extra)
        self.assertEqual("::error" in log, rc != 0, log)
        return rc == 0

    def test_defaults_change_nothing(self) -> None:
        workflow = load()
        inputs = workflow[True]["workflow_call"]["inputs"]
        defaults = {n: inputs[n]["default"] for n in ("build-network", "extra-floating-tag", "build-timeout-minutes")}
        self.assertEqual(defaults, {"build-network": "", "extra-floating-tag": "", "build-timeout-minutes": 45})
        self.assertEqual(
            workflow["jobs"]["build-and-push"]["timeout-minutes"], "${{ inputs.build-timeout-minutes }}"
        )
        self.assertTrue(self.accepts())

    def test_accepted_values(self) -> None:
        self.assertTrue(self.accepts(network="host"))
        for extra in ("stable", "_x", "v-next", "Stable-2.x", "a" * 128):
            with self.subTest(extra=extra):
                self.assertTrue(self.accepts(extra=extra))

    def test_refused_values(self) -> None:
        for network in ("none", "HOST", "host ", "container:x", "$(touch PWNED)"):
            with self.subTest(network=network):
                self.assertFalse(self.accepts(network=network))
        for extra in ("latest", "buildcache", "2", "2.1", "v2", "v1.2.3", "x,enable=true", "{{major}}", "a b",
                      "a\nb", "-x", "a" * 129, "$(touch PWNED)"):
            with self.subTest(extra=extra):
                self.assertFalse(self.accepts(extra=extra))

    def test_checked_before_the_release_tag_exists(self) -> None:
        names = [s.get("name") for s in load()["jobs"]["prepare"]["steps"]]
        self.assertLess(names.index("Check the build inputs"), names.index("Resolve tag"))
        self.assertEqual(
            step("prepare", name="Check the build inputs")["env"],
            {"BUILD_NETWORK": "${{ inputs.build-network }}", "EXTRA_FLOATING_TAG": "${{ inputs.extra-floating-tag }}"},
        )

    def test_host_network_reaches_the_builder_and_the_build(self) -> None:
        buildx = next(
            s
            for s in load()["jobs"]["build-and-push"]["steps"]
            if str(s.get("uses", "")).startswith("docker/setup-buildx-action@")
        )
        self.assertEqual(
            buildx["with"], {"driver-opts": "${{ inputs.build-network == 'host' && 'network=host' || '' }}"}
        )
        build = step("build-and-push", step_id="build")["with"]
        self.assertEqual(build["network"], "${{ inputs.build-network }}")
        self.assertEqual(build["allow"], "${{ inputs.build-network == 'host' && 'network.host' || '' }}")


@unittest.skipUnless(BASH, "bash is required")
class ReleaseBody(Harness, unittest.TestCase):
    """The release body names exactly the tags that were pushed (#116)."""

    def render(self, tag: str, produced: str) -> tuple[int, str, str]:
        s = step("publish-release", name="Write the release body")
        self.assertEqual(
            s.get("env"),
            {"TAG": "${{ needs.prepare.outputs.tag_name }}", "IMAGE_TAGS": "${{ needs.build-and-push.outputs.tags }}"},
        )
        body = self.tmp / "release-body.md"
        body.unlink(missing_ok=True)
        rc, _, log = self.run_script(s["run"], self.tmp, TAG=tag, IMAGE_TAGS=produced)
        return rc, body.read_text(encoding="utf-8") if body.exists() else "", log

    def body(self, tag: str, produced: str) -> str:
        rc, body, log = self.render(tag, produced)
        self.assertEqual(rc, 0, log)
        return body

    @staticmethod
    def listed(body: str) -> list[str]:
        line = next(line for line in body.splitlines() if line.startswith("**Tags:**"))
        return [part.strip().strip("`") for part in line.removeprefix("**Tags:**").split(",")]

    def test_lists_the_applied_tags(self) -> None:
        for latest in (True, False):
            for major in (True, False):
                with self.subTest(latest=latest, major=major):
                    body = self.body("v0.2.7", meta_tags("v0.2.7", latest=latest, major=major))
                    expected = (["0"] if major else []) + ["v0.2.7"] + (["latest"] if latest else [])
                    self.assertEqual(self.listed(body), expected)
                    self.assertIn(f"docker pull {IMAGE}:v0.2.7\n", body)
                    self.assertEqual("`latest` follows only the newest" in body, not latest)

    def test_lists_the_extra_floating_tag(self) -> None:
        body = self.body("v0.2.7", meta_tags("v0.2.7", latest=True, major=True, extra="stable"))
        self.assertEqual(self.listed(body), ["0", "v0.2.7", "latest", "stable"])
        self.assertIn(f"docker pull {IMAGE}:v0.2.7\n", body)

    def test_pulls_the_pushed_reference(self) -> None:
        body = self.body("v1.2.3+build", f"{IMAGE}:v1.2.3-build")
        self.assertIn(f"docker pull {IMAGE}:v1.2.3-build\n", body)

    def test_never_names_a_v_prefixed_major(self) -> None:
        body = self.body("v3.1.4", meta_tags("v3.1.4", latest=True, major=True))
        self.assertNotIn("v{major}", body)
        self.assertNotIn("{", body)
        self.assertNotIn("`v3`", body)
        self.assertIn("`3`", body)
        self.assertNotIn("v{major}", WORKFLOW.read_text(encoding="utf-8"))

    def test_no_pushed_tags_fails_instead_of_guessing(self) -> None:
        rc, body, log = self.render("v1.0.0", "")
        self.assertNotEqual(rc, 0, log)
        self.assertIn("::error", log)
        self.assertNotIn("follows only the newest", body)


if __name__ == "__main__":
    unittest.main()
