"""release-docker.yml records the pushed image digest in the GitHub Release notes.

Publish GitHub Release writes the release body, snapshots the live release body, then
Record the image digest appends the digest record to release-body.md, before the release
action writes the body in one call. The record is one `Image digest:` line; a rebuild that
changed the digest keeps the earlier lines and appends `Rebuilt <UTC date>: old -> new`; the
same digest adds no line. Every check runs before the release action, so a failure leaves
the live release, and its record, untouched. No step edits the release afterwards.

The step scripts are run as the runner runs them: extracted from the workflow YAML, written
to a file and run with `bash --noprofile --norc -eo pipefail <file>`, with only the env the
step declares. A fake `gh` keeps the live release body in a file and accepts only the call
the snapshot makes; a fake release action stands in for softprops/action-gh-release.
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
WORKFLOW = ROOT / ".github" / "workflows" / "release-docker.yml"
# Full path: a bare "bash" lets Windows CreateProcess pick System32's WSL bash, which
# does not pass the environment through.
BASH = shutil.which("bash")
IMAGE = "ghcr.io/example/app"
TAG = "v1.2.3"
REF = f"{IMAGE}:{TAG}"
OLD = "sha256:" + "a" * 64
NEW = "sha256:" + "b" * 64
THIRD = "sha256:" + "c" * 64
WRITE = "Write the release body"
SNAPSHOT = "Snapshot the existing release body"
RECORD = "Record the image digest"
GH_CALL = f"release view {TAG} --json body --jq .body"
REBUILT = r"Rebuilt \d{4}-\d{2}-\d{2}: "
GENERATED = "## What's Changed\n* Fix a thing in #1\n"

# Stands in for gh. Logs every call, accepts only `release view <tag> --json body --jq .body`
# with GH_TOKEN and GH_REPO set, and prints the live body plus a newline, as gh does for a
# --jq string result. $FAKE_GH_FAILS holds how many calls fail with an HTTP 502 first.
FAKE_GH = """#!/bin/bash
printf '%s\\n' "$*" >> "$FAKE_GH_LOG"
if [ -z "${GH_TOKEN:-}" ] || [ -z "${GH_REPO:-}" ]; then echo "fake gh: no GH_TOKEN/GH_REPO" >&2; exit 4; fi
if [ "$#" -ne 7 ] || [ "$1 $2" != "release view" ] || [ "$3" != "$FAKE_GH_TAG" ] \\
  || [ "$4 $5 $6 $7" != "--json body --jq .body" ]; then
  echo "fake gh: unexpected call: $*" >&2; exit 2
fi
n=$(cat "$FAKE_GH_FAILS")
if [ "$n" -gt 0 ]; then
  echo $((n - 1)) > "$FAKE_GH_FAILS"
  echo "HTTP 502: Bad Gateway (https://api.github.com/repos/example/app/releases/tags/$3)" >&2
  exit 1
fi
if [ ! -f "$FAKE_GH_BODY" ]; then echo "release not found" >&2; exit 1; fi
cat "$FAKE_GH_BODY"
echo
"""
FAKE_SLEEP = """#!/bin/bash
printf 'sleep %s\\n' "$*" >> "$FAKE_SLEEP_LOG"
"""


def load_steps() -> list[dict]:
    with WORKFLOW.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)["jobs"]["publish-release"]["steps"]


def step(name: str) -> dict:
    for s in load_steps():
        if s.get("name") == name:
            return s
    raise AssertionError(f"no step {name!r} in publish-release")


def history(text: str) -> list[str]:
    return re.findall(r"^(?:Image digest:|Rebuilt \d{4}-\d{2}-\d{2}:).*$", text, flags=re.MULTILINE)


@unittest.skipUnless(BASH, "bash is required")
class Harness(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        (self.tmp / "bin").mkdir()
        for name, script in (("gh", FAKE_GH), ("sleep", FAKE_SLEEP)):
            path = self.tmp / "bin" / name
            path.write_bytes(script.encode())
            path.chmod(0o755)
        self.work = self.tmp / "work"
        self.work.mkdir()
        self.live = self.tmp / "live-body.md"  # the live release body; absent = no release yet
        self.gh_log = self.tmp / "gh.log"
        self.gh_log.write_text("")
        self.sleep_log = self.tmp / "sleep.log"
        self.sleep_log.write_text("")
        self.fails = self.tmp / "gh-fails"
        self.fails.write_text("0")
        self.runs = 0

    def run_step(self, name: str, **values: str) -> tuple[int, str]:
        """Runs one step's script with exactly the env names the step declares."""
        s = step(name)
        declared = s.get("env", {})
        missing = set(declared) - set(values)
        self.assertFalse(missing, f"{name}: no test value for {sorted(missing)}")
        self.runs += 1
        script = self.tmp / f"step-{self.runs}.sh"
        script.write_bytes(s["run"].encode())
        base = {k: v for k, v in os.environ.items() if not k.startswith(("GH_", "GITHUB_"))}
        run = subprocess.run(
            [BASH, "--noprofile", "--norc", "-eo", "pipefail", script.as_posix()],
            cwd=self.work,
            env={
                **base,
                "PATH": f"{self.tmp / 'bin'}{os.pathsep}{os.environ['PATH']}",
                "FAKE_GH_BODY": str(self.live),
                "FAKE_GH_LOG": str(self.gh_log),
                "FAKE_GH_FAILS": str(self.fails),
                "FAKE_GH_TAG": TAG,
                "FAKE_SLEEP_LOG": str(self.sleep_log),
                **{k: values[k] for k in declared},
            },
            capture_output=True,
            check=False,
        )
        return run.returncode, (run.stdout + run.stderr).decode(errors="replace")

    @staticmethod
    def values(digest: str, tags: str | None) -> dict[str, str]:
        return {
            "TAG": TAG,
            "IMAGE_TAGS": f"{IMAGE}:1\n{REF}\n{IMAGE}:latest" if tags is None else tags,
            "DIGEST": digest,
            "GH_TOKEN": "fake-token",
            "GH_REPO": "example/app",
        }

    def prepare(self, digest: str = NEW, tags: str | None = None) -> tuple[int, str]:
        """The steps before the release action, stopping at the first failure as a job does."""
        log = ""
        for name in (WRITE, SNAPSHOT, RECORD):
            rc, out = self.run_step(name, **self.values(digest, tags))
            log += out
            if rc:
                return rc, log
        return 0, log

    def release_action(self) -> None:
        """softprops/action-gh-release: the live body becomes body_path plus generated notes."""
        body = (self.work / "release-body.md").read_bytes()
        self.live.write_bytes(body + b"\n" + GENERATED.encode())

    def publish(self, digest: str = NEW, tags: str | None = None) -> tuple[int, str]:
        rc, log = self.prepare(digest, tags)
        if rc == 0:
            self.release_action()
        return rc, log

    def text(self) -> str:
        return self.live.read_bytes().decode("utf-8")  # bytes: keep any \r visible

    def gh_calls(self) -> list[str]:
        return self.gh_log.read_text().splitlines()


class RecordImageDigest(Harness):
    def test_first_release_records_the_digest_after_the_tag_list(self) -> None:
        rc, log = self.publish(NEW)
        self.assertEqual(rc, 0, log)
        text = self.text()
        self.assertEqual(history(text), [f"Image digest: {NEW} ({REF})"])
        self.assertLess(text.index("**Tags:**"), text.index("Image digest:"))
        self.assertLess(text.index("Image digest:"), text.index("## What's Changed"))
        self.assertEqual(self.gh_calls(), [GH_CALL])

    def test_same_digest_rerun_adds_no_line(self) -> None:
        self.assertEqual(self.publish(OLD)[0], 0)
        first = self.text()
        for _ in range(2):
            rc, log = self.publish(OLD)
            self.assertEqual(rc, 0, log)
            self.assertIn("already record", log)
        self.assertEqual(self.text(), first)
        self.assertEqual(history(self.text()), [f"Image digest: {OLD} ({REF})"])

    def test_rebuild_appends_a_dated_line_and_chains(self) -> None:
        self.assertEqual(self.publish(OLD)[0], 0)
        rc, log = self.publish(NEW)
        self.assertEqual(rc, 0, log)
        lines = history(self.text())
        self.assertEqual(lines[0], f"Image digest: {OLD} ({REF})")
        self.assertRegex(lines[1], rf"^{REBUILT}{OLD} → {NEW}$")
        self.assertEqual(len(lines), 2)
        self.assertEqual(self.publish(NEW)[0], 0)
        self.assertEqual(history(self.text()), lines)
        self.assertEqual(self.publish(THIRD)[0], 0)
        chained = history(self.text())
        self.assertEqual(chained[:2], lines)
        self.assertRegex(chained[2], rf"^{REBUILT}{NEW} → {THIRD}$")
        self.assertEqual(len(chained), 3)

    def test_record_is_in_the_body_before_the_release_action(self) -> None:
        self.assertEqual(self.publish(OLD)[0], 0)
        before = self.text()
        rc, log = self.prepare(NEW)
        self.assertEqual(rc, 0, log)
        self.assertEqual(self.text(), before, "nothing may touch the live release before the action")
        body = (self.work / "release-body.md").read_bytes().decode("utf-8")
        self.assertTrue(body.startswith("## Docker\n"), body)
        self.assertLess(body.index("**Tags:**"), body.index("Image digest:"))
        self.assertEqual(history(body)[0], f"Image digest: {OLD} ({REF})")
        self.assertRegex(history(body)[1], rf"^{REBUILT}{OLD} → {NEW}$")
        self.assertRegex(body, rf"\n\nImage digest: {OLD} \({re.escape(REF)}\)\n\n{REBUILT}{OLD} → {NEW}\n$")
        self.assertEqual(self.gh_calls(), [GH_CALL, GH_CALL])

    def test_regression_a_failed_run_keeps_the_original_record(self) -> None:
        # The old design let the release action rewrite the body and put the record back
        # with a later `gh release edit`; a failure in between lost the record for good.
        self.assertEqual(self.publish(OLD)[0], 0)
        original = self.text()
        failures = {
            "bad digest": lambda: self.publish("sha256:abc"),
            "no image reference": lambda: self.publish(NEW, tags=f"{IMAGE}:other"),
            "gh fails twice": lambda: (self.fails.write_text("2"), self.publish(NEW))[1],
        }
        for what, run in failures.items():
            with self.subTest(failure=what):
                rc, log = run()
                self.assertNotEqual(rc, 0, log)
                self.assertIn("::error", log)
                self.assertEqual(self.text(), original)
                self.fails.write_text("0")
        # A run that wrote the release and then failed in some later job or step: the
        # record is already in the live body, so nothing is lost.
        self.assertEqual(self.publish(NEW)[0], 0)
        rc, log = self.publish(THIRD)
        self.assertEqual(rc, 0, log)
        lines = history(self.text())
        self.assertEqual(lines[0], f"Image digest: {OLD} ({REF})")
        self.assertRegex(lines[1], rf"^{REBUILT}{OLD} → {NEW}$")
        self.assertRegex(lines[2], rf"^{REBUILT}{NEW} → {THIRD}$")
        self.assertEqual(len(lines), 3)

    def test_unreadable_record_fails_and_stays_for_a_hand_fix(self) -> None:
        good = f"## Docker\n\nImage digest: {OLD} ({REF})\n"
        self.live.write_text(f"{good}\nRebuilt 2026-01-02: see the registry\n", encoding="utf-8")
        broken = self.text()
        rc, log = self.publish(NEW)
        self.assertNotEqual(rc, 0, log)
        self.assertIn("::error title=Unreadable digest record::", log)
        self.assertIn("fix or remove it by hand in the release notes", log)
        self.assertEqual(self.text(), broken, "the line to fix must still be in the live notes")
        self.live.write_text(good, encoding="utf-8")  # the hand fix
        rc, log = self.publish(NEW)
        self.assertEqual(rc, 0, log)
        lines = history(self.text())
        self.assertEqual(lines[0], f"Image digest: {OLD} ({REF})")
        self.assertRegex(lines[1], rf"^{REBUILT}{OLD} → {NEW}$")

    def test_crlf_notes_are_carried_over_without_carriage_returns(self) -> None:
        # Notes edited in the web UI can have CRLF endings. Git for Windows' grep strips the
        # CRs itself, so this guards the step's own stripping only where CI runs it (Linux).
        self.live.write_bytes(
            f"notes\r\n\r\nImage digest: {OLD} ({REF})\r\n\r\nRebuilt 2026-01-02: {OLD} → {NEW}\r\n".encode()
        )
        rc, log = self.publish(NEW)
        self.assertEqual(rc, 0, log)
        self.assertNotIn("\r", self.text())
        self.assertEqual(history(self.text()), [f"Image digest: {OLD} ({REF})", f"Rebuilt 2026-01-02: {OLD} → {NEW}"])

    def test_missing_or_malformed_digest_fails_before_the_release(self) -> None:
        for bad in ("", "sha256:abc", "latest", NEW.upper(), NEW + "x", NEW + "\n" + OLD):
            with self.subTest(digest=bad):
                rc, log = self.publish(bad)
                self.assertNotEqual(rc, 0, log)
                self.assertIn("::error title=No image digest::", log)
                self.assertFalse(self.live.exists(), "no release may be written")

    def test_missing_image_reference_fails_before_the_release(self) -> None:
        rc, log = self.publish(NEW, tags=f"{IMAGE}:other")
        self.assertNotEqual(rc, 0, log)
        self.assertIn("::error", log)
        self.assertFalse(self.live.exists())

    def test_missing_or_unreadable_snapshot_fails(self) -> None:
        values = self.values(NEW, None)
        self.assertEqual(self.run_step(WRITE, **values)[0], 0)
        body = self.work / "release-body.md"
        written = body.read_bytes()
        rc, log = self.run_step(RECORD, **values)
        self.assertNotEqual(rc, 0, log)
        self.assertIn("::error title=No release body snapshot::", log)
        # A snapshot grep cannot read (exit 2) must not pass for "no record yet" (exit 1).
        (self.work / "prior-release-body.md").mkdir()
        rc, log = self.run_step(RECORD, **values)
        self.assertNotEqual(rc, 0, log)
        self.assertEqual(body.read_bytes(), written)
        self.assertNotIn("Image digest:", body.read_text(encoding="utf-8"))

    def test_missing_release_body_fails(self) -> None:
        (self.work / "prior-release-body.md").write_text("")
        rc, log = self.run_step(RECORD, **self.values(NEW, None))
        self.assertNotEqual(rc, 0, log)
        self.assertIn("::error title=No release body::", log)

    def test_logs_only_the_reference_and_digests(self) -> None:
        self.live.write_text(f"secret-looking body text\n\nImage digest: {OLD} ({REF})\n", encoding="utf-8")
        rc, log = self.publish(NEW)
        self.assertEqual(rc, 0, log)
        self.assertNotIn("secret-looking", log)
        self.assertNotIn("Image digest:", log)
        self.assertIn(NEW, log)


class SnapshotReleaseBody(Harness):
    def snapshot(self) -> tuple[int, str]:
        return self.run_step(SNAPSHOT, **self.values(NEW, None))

    def snapshot_file(self) -> Path:
        return self.work / "prior-release-body.md"

    def test_no_release_is_an_empty_snapshot(self) -> None:
        rc, log = self.snapshot()
        self.assertEqual(rc, 0, log)
        self.assertEqual(self.snapshot_file().read_bytes(), b"")
        self.assertEqual(self.gh_calls(), [GH_CALL])
        self.assertEqual(self.sleep_log.read_text(), "")

    def test_keeps_the_existing_body(self) -> None:
        self.live.write_text(f"Image digest: {OLD} ({REF})", encoding="utf-8")
        rc, log = self.snapshot()
        self.assertEqual(rc, 0, log)
        self.assertEqual(self.snapshot_file().read_text(encoding="utf-8"), self.text() + "\n")

    def test_retries_a_transient_failure_once(self) -> None:
        self.live.write_text("body", encoding="utf-8")
        self.fails.write_text("1")
        rc, log = self.snapshot()
        self.assertEqual(rc, 0, log)
        self.assertIn("HTTP 502", log)
        self.assertEqual(self.gh_calls(), [GH_CALL, GH_CALL])
        self.assertEqual(self.sleep_log.read_text().splitlines(), ["sleep 10"])
        self.assertEqual(self.snapshot_file().read_text(encoding="utf-8"), "body\n")

    def test_fails_after_a_second_failure(self) -> None:
        self.live.write_text("body", encoding="utf-8")
        self.fails.write_text("5")
        rc, log = self.snapshot()
        self.assertNotEqual(rc, 0, log)
        self.assertIn("::error title=Cannot read the release::", log)
        self.assertEqual(log.count("HTTP 502"), 2)
        self.assertEqual(self.gh_calls(), [GH_CALL, GH_CALL])
        self.assertEqual(self.sleep_log.read_text().splitlines(), ["sleep 10"])
        self.assertFalse(self.snapshot_file().exists())

    def test_fake_gh_rejects_any_other_call(self) -> None:
        gh = (self.tmp / "bin" / "gh").as_posix()
        env = {
            **os.environ,
            "FAKE_GH_LOG": str(self.gh_log),
            "FAKE_GH_FAILS": str(self.fails),
            "FAKE_GH_BODY": str(self.live),
            "FAKE_GH_TAG": TAG,
            "GH_TOKEN": "t",
            "GH_REPO": "r",
        }
        for args in (["release", "view", TAG, "--json", "body"], ["release", "edit", TAG, "--notes-file", "x"]):
            with self.subTest(args=args):
                run = subprocess.run([BASH, gh, *args], env=env, capture_output=True, check=False)
                self.assertEqual(run.returncode, 2, run.stderr)


class Structure(unittest.TestCase):
    def test_record_runs_before_the_release_action_and_nothing_edits_after(self) -> None:
        steps = load_steps()
        names = [s.get("name") or s.get("uses") for s in steps]
        action = next(n for n in names if str(n).startswith("softprops/action-gh-release@"))
        order = [WRITE, SNAPSHOT, RECORD, action]
        self.assertEqual([names.index(n) for n in order], sorted(names.index(n) for n in order))
        self.assertEqual(names.index(action), len(names) - 1, "no step may run after the release action")
        self.assertEqual(steps[-1]["with"]["body_path"], "release-body.md")
        for s in steps:
            run = s.get("run", "")
            self.assertNotRegex(run, r"\bgh\s+release\s+(edit|create|upload|delete)\b")
            self.assertNotRegex(run, r"\bgh\s+api\b")

    def test_env_maps(self) -> None:
        self.assertEqual(
            step(SNAPSHOT)["env"],
            {
                "TAG": "${{ needs.prepare.outputs.tag_name }}",
                "GH_TOKEN": "${{ secrets.GITHUB_TOKEN }}",
                "GH_REPO": "${{ github.repository }}",
            },
        )
        # Record the image digest calls no API, so it gets no token.
        self.assertEqual(
            step(RECORD)["env"],
            {
                "TAG": "${{ needs.prepare.outputs.tag_name }}",
                "IMAGE_TAGS": "${{ needs.build-and-push.outputs.tags }}",
                "DIGEST": "${{ needs.build-and-push.outputs.digest }}",
            },
        )

    def test_scripts_take_input_only_from_env_and_print_no_body(self) -> None:
        for name in (SNAPSHOT, RECORD):
            with self.subTest(step=name):
                s = step(name)
                self.assertNotIn("uses", s)
                self.assertNotIn("${{", s["run"])
                self.assertIsNone(re.search(r"\bset -x\b", s["run"]))
                self.assertNotIn("GITHUB_OUTPUT", s["run"])
                self.assertNotIn("GITHUB_ENV", s["run"])
                self.assertNotRegex(s["run"], r"\bcat\b[^|>\n]*release-body")


if __name__ == "__main__":
    unittest.main()
