"""The test/e2e aggregate job of ci.yml counts the coverage of the shards before it combines it."""

from __future__ import annotations

import unittest

from workflow_script import TOOLS, WorkflowScriptCase, load, step

JOBS = ("test", "e2e")
RCLONE = """
[ "$1" = copy ] && shift; [ "$1" = --no-traverse ] && shift
src="${1/#:s3:/$STORE/}"; dest="${2/#:s3:/$STORE/}"
case "$src" in *$BROKEN*) echo "no connection" >&2; exit 1 ;; esac
[ -e "$src" ] || { echo "directory not found" >&2; exit 3; }
mkdir -p "$dest"
if [ -d "$src" ]; then cp -R "$src/." "$dest/"; else cp "$src" "$dest/"; fi
"""


@unittest.skipUnless(TOOLS, "needs bash, git and jq")
class ShardCoverage(WorkflowScriptCase):
    def setUp(self) -> None:
        super().setUp()
        self.shim("rclone", RCLONE)
        self.shim("python", 'echo "python $*"')

    def tmp_reset(self) -> None:
        self.tmp = self.tmp / "next"
        self.tmp.mkdir()

    def run_step(self, job: str, name: str, folder: str, **env: str) -> tuple[int, str]:
        """Run one step; `folder` is the machine, with its own workspace and temp folder."""
        workspace, temp = self.tmp / folder / "work", self.tmp / folder / "temp"
        workspace.mkdir(parents=True, exist_ok=True)
        temp.mkdir(exist_ok=True)
        code, _, log = self.run_script(
            step("ci.yml", job, name)["run"], workspace,
            RUNNER_TEMP=temp.as_posix(), STORE=(self.tmp / "store").as_posix(),
            GITHUB_REPOSITORY="o/r", GITHUB_RUN_ID="7",
            CI_S3_ENDPOINT="https://s3.example.com", CI_S3_ACCESS_KEY="k", CI_S3_SECRET_KEY="s",
            **{"BROKEN": "nothing-is-broken", "ARTIFACT_PATH": ".coverage.*", **env},
        )
        return code, log

    def store(self, job: str, shard: int, attempt: int, content: str = "x") -> None:
        folder = f"shard-{shard}-{attempt}"
        (self.tmp / folder / "work").mkdir(parents=True)
        (self.tmp / folder / "work" / f".coverage.{shard}").write_text(content, encoding="utf-8")
        code, log = self.run_step(
            f"{job}-shard", "Store shard coverage on the self-hosted artifact store", folder,
            ARTIFACT_NAME=f"{job}-shard-coverage-{shard}", GITHUB_RUN_ATTEMPT=str(attempt),
        )
        self.assertEqual((code, "::warning" in log), (0, False), log)

    def download(self, job: str, attempt: int, total: int = 2, **env: str) -> str:
        code, log = self.run_step(
            job, "Download shard coverage from the self-hosted store", "aggregate",
            GITHUB_RUN_ATTEMPT=str(attempt), TOTAL=str(total), **env,
        )
        self.assertEqual(code, 0, log)
        return log

    def combine(self, job: str, fail_under: str, total: int = 2) -> tuple[int, str]:
        return self.run_step(
            job, "Combine shard coverage", "aggregate", FAIL_UNDER=fail_under, TOTAL=str(total)
        )

    def found(self, *shards: int) -> None:
        for shard in shards:
            folder = self.tmp / "aggregate" / "temp" / "shard-coverage" / f"shard-{shard}"
            folder.mkdir(parents=True)
            (folder / f".coverage.{shard}").write_text("x", encoding="utf-8")

    def test_all_shards_are_combined(self) -> None:
        for job in JOBS:
            with self.subTest(job=job):
                self.tmp_reset()
                self.found(1, 2)
                code, log = self.combine(job, "80")
                self.assertEqual(code, 0, log)
                self.assertNotIn("::", log.replace("::add-mask::", ""))
                self.assertIn("Combined 2 shard coverage file(s)", log)
                self.assertRegex(log, r"python -m coverage combine \S+/shard-1 \S+/shard-2\n")
                self.assertIn("coverage report --fail-under=80", log)

    def test_a_missing_shard_fails_the_gate_and_is_named(self) -> None:
        for job in JOBS:
            for fail_under in ("80", "87.5"):
                with self.subTest(job=job, fail_under=fail_under):
                    self.tmp_reset()
                    self.found(1)
                    code, log = self.combine(job, fail_under)
                    self.assertEqual(code, 1, log)
                    self.assertIn("::error", log)
                    self.assertIn("shard 2 (of 2) is missing", log)
                    self.assertIn("Re-run all jobs", log)
                    self.assertNotIn("coverage report", log)

    def test_a_missing_shard_only_warns_without_a_gate(self) -> None:
        for job in JOBS:
            with self.subTest(job=job):
                self.tmp_reset()
                self.found(2)
                code, log = self.combine(job, "0", total=3)
                self.assertEqual(code, 0, log)
                self.assertIn("::warning", log)
                self.assertIn("shard 1, 3 (of 3) is missing", log)
                self.assertTrue(log.rstrip().endswith("python -m coverage report"), log)

    def test_one_shard_without_coverage_ends_as_before(self) -> None:
        for job in JOBS:
            for fail_under, expected, level in (("80", 1, "::error"), ("0", 0, "::warning")):
                with self.subTest(job=job, fail_under=fail_under):
                    self.tmp_reset()
                    code, log = self.combine(job, fail_under, total=1)
                    self.assertEqual(code, expected, log)
                    self.assertIn(f"{level} title=Coverage not combined::No .coverage.* data files", log)
                    self.assertNotIn("python -m", log)

    def test_rerun_of_the_red_shard_takes_the_other_one_from_the_attempt_before(self) -> None:
        for job in JOBS:
            with self.subTest(job=job):
                self.tmp_reset()
                self.store(job, 1, 1, "first")
                self.store(job, 2, 1, "old")
                self.store(job, 2, 2, "new")
                log = self.download(job, 2)
                self.assertIn("Shard 1: coverage from attempt 1", log)
                self.assertNotIn("::warning", log)
                root = self.tmp / "aggregate" / "temp" / "shard-coverage"
                self.assertEqual((root / "shard-1" / ".coverage.1").read_text(encoding="utf-8"), "first")
                self.assertEqual((root / "shard-2" / ".coverage.2").read_text(encoding="utf-8"), "new")
                code, log = self.combine(job, "80")
                self.assertEqual(code, 0, log)

    def test_a_shard_that_no_attempt_stored_is_missing(self) -> None:
        self.store("test", 1, 1)
        self.assertIn("Shard 2 coverage was not found", self.download("test", 2))
        code, log = self.combine("test", "80")
        self.assertEqual(code, 1, log)

    def test_a_store_error_does_not_bring_back_an_older_result(self) -> None:
        for attempt in (1, 2):
            for shard in (1, 2):
                self.store("test", shard, attempt)
        log = self.download("test", 2, BROKEN="7-2/test-shard-coverage/test-shard-coverage-2")
        self.assertIn("Shard 2 coverage was not found", log)
        code, log = self.combine("test", "80")
        self.assertEqual(code, 1, log)

    def test_the_github_store_keeps_the_hidden_files_and_the_shard_number(self) -> None:
        for job in JOBS:
            with self.subTest(job=job):
                self.tmp_reset()
                work = self.tmp / "runner" / "work" / "sub dir"
                work.mkdir(parents=True)
                (work / ".coverage.a").write_text("x", encoding="utf-8")
                code, log = self.run_step(
                    f"{job}-shard", "Collect shard coverage", "runner",
                    ARTIFACT_PATH="sub dir/.coverage.*\nnothing.*", SHARD="2",
                )
                self.assertEqual(code, 0, log)
                self.assertTrue((self.tmp / "runner/temp/shard-coverage/shard-2/.coverage.a").is_file())
                upload = step("ci.yml", f"{job}-shard", "Upload shard coverage")["with"]
                self.assertIs(upload["include-hidden-files"], True)
                self.assertEqual(upload["path"], "${{ runner.temp }}/shard-coverage/")
                download = step("ci.yml", job, "Download shard coverage artifacts")["with"]
                self.assertEqual(download["path"], "${{ runner.temp }}/shard-coverage")
                self.assertIs(download["merge-multiple"], True)

    def test_without_the_input_no_step_runs(self) -> None:
        for job in ("test", "test-shard", "e2e", "e2e-shard"):
            for entry in load("ci.yml")["jobs"][job]["steps"]:
                if "coverage" in entry.get("name", "").lower():
                    with self.subTest(job=job, step=entry["name"]):
                        self.assertIn("inputs.shard-coverage-path != ''", entry["if"])


if __name__ == "__main__":
    unittest.main()
