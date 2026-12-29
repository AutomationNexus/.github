"""The stricter shared checks are switched on by an input; without it a caller sees no change."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from workflow_script import TOOLS, WORKFLOWS, WorkflowScriptCase, load, step


def inputs(workflow: str) -> dict:
    return load(workflow)[True]["workflow_call"]["inputs"]


@unittest.skipUnless(TOOLS, "needs bash, git and jq")
class Shellcheck(WorkflowScriptCase):
    """A false shellcheck: a file with ERR has an error, one with WARN a warning."""

    def setUp(self) -> None:
        super().setUp()
        self.repo = self.tmp / "repo"
        (self.repo / "legacy").mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=self.repo, env=self.env, check=True)
        self.shim(
            "shellcheck",
            'want="ERR|WARN"\n'
            '[ "$1" = --severity=error ] && want="ERR"\n'
            'while [ "$1" != -- ]; do shift; done; shift\n'
            'if grep -HE "$want" "$@"; then exit 1; fi',
        )

    def check(self, files: dict[str, str], **env: str) -> tuple[int, str]:
        for name, text in files.items():
            (self.repo / name).write_text(text, encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=self.repo, env=self.env, check=True)
        declared = inputs("ci.yml")
        env = {
            "SEVERITY": declared["shellcheck-severity"]["default"],
            "EXCLUDE": declared["shellcheck-exclude"]["default"],
            **env,
        }
        script = step("ci.yml", "quick-checks", "Shell scripts (shellcheck)")["run"]
        code, _, log = self.run_script(script, self.repo, RUNNER_TEMP=self.tmp.as_posix(), **env)
        return code, log

    def test_default_prints_the_findings_and_passes(self) -> None:
        code, log = self.check({"a.sh": "ERR\n", "b c.sh": "WARN\n"})
        self.assertEqual(code, 0, log)
        self.assertIn("a.sh:ERR", log)
        self.assertIn("b c.sh:WARN", log)
        self.assertNotIn("::error", log)

    def test_error_fails_on_an_error_only(self) -> None:
        code, log = self.check({"a.sh": "WARN\n"}, SEVERITY="error")
        self.assertEqual(code, 0, log)
        code, log = self.check({"a.sh": "ERR\n"}, SEVERITY="error")
        self.assertEqual(code, 1, log)
        self.assertIn("a.sh:ERR", log)

    def test_excluded_paths_are_left_out(self) -> None:
        files = {"a.sh": "ok\n", "legacy/old.sh": "ERR\n"}
        code, log = self.check(files, SEVERITY="error", EXCLUDE="legacy/ other/*.sh")
        self.assertEqual(code, 0, log)
        self.assertNotIn("old.sh", log)

    def test_an_exclude_that_git_refuses_fails(self) -> None:
        for exclude in ("/legacy/", "../x"):
            code, log = self.check({"a.sh": "ERR\n"}, SEVERITY="error", EXCLUDE=exclude)
            self.assertNotEqual(code, 0, log)
            self.assertNotIn("No .sh files.", log)

    def test_no_scripts_passes_and_a_wrong_severity_fails(self) -> None:
        code, log = self.check({"a.txt": "ERR\n"}, SEVERITY="error")
        self.assertEqual((code, log.strip()), (0, "No .sh files."))
        code, log = self.check({}, SEVERITY="errors")
        self.assertEqual(code, 1, log)


@unittest.skipUnless(TOOLS, "needs bash, git and jq")
class Semgrep(WorkflowScriptCase):
    def summary(self, report: str | None, fail_on_error: bool | None = None) -> tuple[int, str]:
        if fail_on_error is None:
            fail_on_error = inputs("semgrep.yml")["fail-on-error"]["default"]
        path = self.tmp / "semgrep-report.json"
        path.unlink(missing_ok=True)
        if report is not None:
            path.write_text(report, encoding="utf-8")
        script = step("semgrep.yml", "semgrep", "Summarize findings")["run"]
        code, _, log = self.run_script(script, self.tmp, FAIL_ON_ERROR=str(fail_on_error).lower())
        return code, log

    @staticmethod
    def report(severity: str) -> str:
        finding = {"extra": {"severity": severity}, "path": "a.py", "start": {"line": 3}, "check_id": "rule"}
        return json.dumps({"results": [finding]})

    def test_default_never_fails(self) -> None:
        for report in (None, "", "not json", '{"results": []}', self.report("ERROR")):
            code, log = self.summary(report)
            self.assertEqual(code, 0, log)
        self.assertIn("ERROR a.py:3 rule", log)
        self.assertIn("ERROR: 1  WARNING: 0", log)

    def test_strict_fails_on_an_error_or_without_a_report(self) -> None:
        for report in (None, "", "not json", "{}", self.report("ERROR")):
            code, log = self.summary(report, True)
            self.assertEqual(code, 1, log)
        for report in ('{"results": []}', self.report("WARNING")):
            code, log = self.summary(report, True)
            self.assertEqual(code, 0, log)

    def test_a_broken_scan_fails_only_in_strict_mode(self) -> None:
        self.shim("semgrep", "exit 7")
        script = step("semgrep.yml", "semgrep", "Scan")["run"]
        for strict, expected in (("false", 0), ("true", 1)):
            code, _, log = self.run_script(script, self.tmp, FAIL_ON_ERROR=strict)
            self.assertEqual(code, expected, log)


@unittest.skipUnless(TOOLS, "needs bash, git and jq")
class Security(WorkflowScriptCase):
    def bandit(self, findings: bool) -> tuple[int, str]:
        self.shim(
            "bandit",
            'case "$*" in *"-o bandit-report.json"*) echo report > bandit-report.json;; *) echo "a.py:3 finding";; esac\n'
            f'case "$*" in *--exit-zero*) exit 0;; *) exit {int(findings)};; esac',
        )
        script = step("ci.yml", "security", "bandit")["run"]
        code, _, log = self.run_script(script.replace("${{ inputs.security-paths }}", "src"), self.tmp)
        self.assertTrue((self.tmp / "bandit-report.json").exists())
        return code, log

    def test_bandit_findings_fail_the_job_and_are_in_the_log(self) -> None:
        code, log = self.bandit(findings=True)
        self.assertEqual(code, 1, log)
        self.assertIn("a.py:3 finding", log)
        self.assertEqual(self.bandit(findings=False)[0], 0)

    def test_tools_have_a_fixed_version(self) -> None:
        for name in ("ci.yml", "docs.yml", "semgrep.yml"):
            text = (WORKFLOWS / name).read_text(encoding="utf-8")
            for tool in ("yamllint", "shellcheck-py", "bandit", "pip-audit", "mkdocs-material", "semgrep"):
                for found in re.findall(rf"(?:pip.? install|pkgs=).*?[ \"]{tool}(?![-\w])(.{{2}})", text):
                    self.assertEqual(found, "==", f"{name}: {tool}")


@unittest.skipUnless(TOOLS, "needs bash, git and jq")
class SecretScan(WorkflowScriptCase):
    NAME = "No secrets in the new commits"

    def setUp(self) -> None:
        super().setUp()
        self.new_repo()
        self.shim("curl", "exit 0")
        self.shim("sha256sum", "exit ${BAD_SUM:-0}")
        self.gitleaks('echo "ran $*"; exit ${LEAKS:-0}')

    def gitleaks(self, body: str) -> None:
        """The program that the step "unpacks"."""
        self.shim("unpacked", body)
        self.shim("tar", f'cp "{(self.shims / "unpacked").as_posix()}" "$4/gitleaks"')

    def new_repo(self) -> None:
        self.repo = Path(tempfile.mkdtemp(dir=self.tmp))
        self.git("init", "-q")
        self.git("commit", "-q", "--allow-empty", "-m", "base")
        self.git("update-ref", "refs/remotes/origin/dev", "HEAD")
        self.git("commit", "-q", "--allow-empty", "-m", "new")

    def git(self, *args: str) -> str:
        run = subprocess.run(["git", *args], cwd=self.repo, env=self.env, check=True, capture_output=True, text=True)
        return run.stdout.strip()

    def scan(self, base: str = "dev", **env: str) -> tuple[int, str]:
        script = step("ci.yml", "quick-checks", self.NAME)["run"]
        env = {"BASE_REF": base, "HEAD_SHA": self.git("rev-parse", "HEAD"), "GITLEAKS_VERSION": "1", **env}
        code, _, log = self.run_script(script, self.repo, RUNNER_TEMP=self.tmp.as_posix(), GITLEAKS_SHA256="0", **env)
        return code, log

    def test_off_by_default(self) -> None:
        self.assertIs(inputs("ci.yml")["secret-scan"]["default"], False)
        self.assertEqual(step("ci.yml", "quick-checks", self.NAME)["if"], "inputs.secret-scan")

    def test_only_the_new_commits_are_searched_and_masked(self) -> None:
        code, log = self.scan()
        self.assertEqual(code, 0, log)
        self.assertIn("Commits to search: 1", log)
        self.assertRegex(log, rf"--log-opts=\S+ origin/dev\.\.{self.git('rev-parse', 'HEAD')} ")
        self.assertIn("--redact", log)

    def test_a_finding_a_wrong_checksum_and_an_unknown_base_fail(self) -> None:
        for base, env in (("dev", {"LEAKS": "1"}), ("dev", {"BAD_SUM": "1"}), ("gone", {})):
            code, log = self.scan(base, **env)
            self.assertNotEqual(code, 0, log)
            self.assertEqual("ran" in log, "LEAKS" in env, log)

    def test_a_git_that_refuses_the_options_fails(self) -> None:
        # gitleaks itself ends green then.
        real = Path(shutil.which("git")).as_posix()
        self.shim("git", f'case "$*" in *--diff-merges*) echo "unknown option" >&2; exit 129;; esac\nexec "{real}" "$@"')
        code, log = self.scan()
        self.assertEqual(code, 129, log)
        self.assertNotIn("ran", log)

    def merge(self, resolved: str | None) -> None:
        """Merge dev into the branch: with a conflict resolved to this text, or without one."""
        file = self.repo / "a.txt"
        rule = '[[rules]]\nid = "marker"\nregex = "MARKER[0-9]+"\n'
        (self.repo / ".gitleaks.toml").write_text(rule, encoding="utf-8")
        file.write_text("base\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "start")
        self.git("checkout", "-q", "-b", "work")
        (file if resolved else self.repo / "b.txt").write_text("work\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "work")
        self.git("checkout", "-q", "-b", "trunk", "HEAD~1")
        file.write_text("trunk\n", encoding="utf-8")
        self.git("commit", "-q", "-a", "-m", "trunk")
        self.git("update-ref", "refs/remotes/origin/dev", "HEAD")
        self.git("checkout", "-q", "work")
        if resolved is None:
            self.git("merge", "-q", "--no-edit", "trunk")
            return
        with self.assertRaises(subprocess.CalledProcessError):
            self.git("merge", "-q", "trunk")
        file.write_text(resolved, encoding="utf-8")
        self.git("commit", "-q", "-a", "-m", "merge")

    def check_merges(self) -> None:
        for resolved, expected in ((None, 0), ("both\n", 0), ("MARKER1\n", 1)):
            with self.subTest(resolved=resolved):
                self.new_repo()
                self.merge(resolved)
                code, log = self.scan()
                self.assertEqual(code, expected, log)

    def test_a_secret_typed_in_a_merge_is_found(self) -> None:
        # Reads the commits as gitleaks does, and like it ends green when git fails.
        self.gitleaks(
            'for a in "$@"; do case "$a" in --log-opts=*) opts=${a#*=};; esac; done\n'
            "if git log -p -U0 $opts | grep '^+.*MARKER'; then exit 1; fi"
        )
        self.check_merges()

    @unittest.skipUnless(shutil.which("gitleaks"), "needs gitleaks")
    def test_the_real_gitleaks_finds_it_too(self) -> None:
        self.gitleaks(f'exec "{Path(shutil.which("gitleaks")).as_posix()}" "$@"')
        self.check_merges()


@unittest.skipUnless(TOOLS, "needs bash, git and jq")
class HomeAssistantVersion(WorkflowScriptCase):
    def test_the_input_decides_the_image_and_its_default_is_the_only_version(self) -> None:
        self.shim("docker", 'echo "$*"')
        check = step("ci.yml", "ha-validate", "HA config check")
        self.assertEqual(check["env"], {"HA_VERSION": "${{ inputs.ha-version }}"})
        default = inputs("ci.yml")["ha-version"]["default"]
        for version in (default, "2030.1.2"):
            code, _, log = self.run_script(check["run"], self.tmp, HA_VERSION=version)
            self.assertEqual(code, 0, log)
            self.assertIn(f"/home-assistant:{version} ", log)
        text = "".join(p.read_text(encoding="utf-8") for p in WORKFLOWS.glob("*.yml"))
        self.assertEqual(text.count(default), 1)


if __name__ == "__main__":
    unittest.main()
