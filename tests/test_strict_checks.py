"""The stricter shared checks are switched on by an input; without it a caller sees no change."""

from __future__ import annotations

import subprocess
import unittest

from workflow_script import TOOLS, WorkflowScriptCase, load, step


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
        code, _, log = self.run_script(script, self.repo, **env)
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

    def test_no_scripts_passes_and_a_wrong_severity_fails(self) -> None:
        code, log = self.check({"a.txt": "ERR\n"}, SEVERITY="error")
        self.assertEqual((code, log.strip()), (0, "No .sh files."))
        code, log = self.check({}, SEVERITY="errors")
        self.assertEqual(code, 1, log)


if __name__ == "__main__":
    unittest.main()
