"""scripts/bootstrap-org-project.sh works on the board with the fixed number and never makes a
second one by accident. `gh` is a fake that answers from files and logs every call."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "bootstrap-org-project.sh"
BASH = shutil.which("bash")

FAKE_GH = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$FAKE_GH_DIR/calls.txt"
case "$1 $2" in
  "project list") [ ! -e "$FAKE_GH_DIR/list-fails" ] || exit 1; cat "$FAKE_GH_DIR/list.json" ;;
  "project create") echo '{"number": 7}' ;;
  "project view") echo '{"id": "PVT_fake"}' ;;
  "project field-list") cat "$FAKE_GH_DIR/fields.json" ;;
  *) exit 1 ;;
esac
"""


@unittest.skipUnless(BASH and shutil.which("python3"), "requires bash and python3")
class BoardNumberTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        gh = self.dir / "bin" / "gh"
        gh.parent.mkdir()
        gh.write_text(FAKE_GH, newline="\n")
        gh.chmod(0o755)
        fields = [{"id": "F1", "name": "Status", "options": [{"id": "O1", "name": "Backlog"}]},
                  {"id": "F2", "name": "Area/Type"}]
        (self.dir / "fields.json").write_text(json.dumps({"fields": fields}))
        self.boards((1, "Delivery \u2014 renamed"), (4, "Another board"))

    def boards(self, *boards: tuple[int, str]) -> None:
        payload = {"projects": [{"number": n, "title": t} for n, t in boards]}
        (self.dir / "list.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def run_script(self, *args: str) -> tuple[subprocess.CompletedProcess[str], list[str]]:
        env = os.environ.copy()
        env.pop("PYTHONUTF8", None)
        path_key = next(k for k in env if k.upper() == "PATH")
        env[path_key] = str(self.dir / "bin") + os.pathsep + env[path_key]
        env["FAKE_GH_DIR"] = self.dir.as_posix()
        res = subprocess.run((BASH, str(SCRIPT), *args), capture_output=True, encoding="utf-8",
                             env=env, check=False)
        calls = self.dir / "calls.txt"
        return res, calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []

    def assert_nothing_written(self, calls: list[str]) -> None:
        self.assertEqual([], [c for c in calls if not re.match(r"project (list|view|field-list) ", c)])

    def test_the_board_is_found_by_its_number_whatever_its_title(self) -> None:
        for args in ((), ("--dry-run",), ("--create",)):
            with self.subTest(args=args):
                res, calls = self.run_script(*args)
                self.assertEqual(0, res.returncode, res.stdout + res.stderr)
                self.assertIn("Project #1 ", res.stdout)
                self.assert_nothing_written(calls)

    def test_a_missing_board_is_an_error_without_the_switch(self) -> None:
        self.boards((4, "Another board"))
        res, calls = self.run_script()
        self.assertEqual(1, res.returncode, res.stdout + res.stderr)
        self.assertIn("--create", res.stderr)
        self.assert_nothing_written(calls)

    def test_only_the_switch_creates_a_board(self) -> None:
        self.boards()
        res, calls = self.run_script("--create", "--dry-run")
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assert_nothing_written(calls)
        res, calls = self.run_script("--create")
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertEqual(1, sum(c.startswith("project create ") for c in calls), calls)
        self.assertIn("Project #7 ", res.stdout)

    def test_a_failed_lookup_never_creates_a_board(self) -> None:
        (self.dir / "list-fails").write_text("")
        res, calls = self.run_script("--create")
        self.assertNotEqual(0, res.returncode, res.stdout + res.stderr)
        self.assert_nothing_written(calls)

    def test_a_mistyped_switch_stops_before_any_call(self) -> None:
        res, calls = self.run_script("--dryrun")
        self.assertEqual(2, res.returncode, res.stdout + res.stderr)
        self.assertEqual([], calls)

    def test_the_number_is_the_one_the_board_workflows_use(self) -> None:
        number = re.search(r"^NUMBER=(\d+)$", SCRIPT.read_text(encoding="utf-8"), re.MULTILINE)
        assert number is not None
        for name in ("org-project-sync.yml", "board-digest.yml"):
            text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
            self.assertIn(f'PROJECT_NUMBER: "{number.group(1)}"', text, name)


if __name__ == "__main__":
    unittest.main()
