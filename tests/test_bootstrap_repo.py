"""scripts/bootstrap-repo.sh against a false `gh` and a local bare repository."""

from __future__ import annotations

import subprocess
import unittest

import yaml
from workflow_script import BASH, ROOT, TOOLS, WorkflowScriptCase

GH = r"""
echo "$*" >> "$STATE/calls"
case "$*" in
  "secret set "*) if git -C "$STATE/bare" rev-parse -q --verify main >/dev/null; then echo late; else echo early; fi >> "$STATE/secrets" ;;
  *"/commits?per_page=1"*) git -C "$STATE/bare" rev-parse -q --verify main ;;
  "repo clone "*) git clone -q "$STATE/bare" "$4" 2>/dev/null ;;
  *"--jq .default_branch") echo main ;;
  *"/contents/.github/workflows?ref="*) git -C "$STATE/bare" ls-tree --name-only main .github/workflows/ ;;
  *"-X PUT "*"/contents/"*)
    for a in "$@"; do case "$a" in content=*) printf '%s' "${a#content=}" | base64 -d > "$STATE/put/$(basename "$4")" ;; esac; done ;;
  *"/contents/"*)
    path="${2#*/contents/}"; path="${path%%\?*}"
    body=$(git -C "$STATE/bare" show "main:$path" | tr -d '\r' | base64 | tr -d '\n')
    printf '{"sha":"s","content":"%s"}' "$body" ;;
  *"/git/refs/heads/main"*) echo abc ;;
esac
"""


@unittest.skipUnless(TOOLS, "needs bash, git and jq")
class BootstrapRepo(WorkflowScriptCase):
    def setUp(self) -> None:
        super().setUp()
        (self.tmp / "put").mkdir()
        subprocess.run(["git", "init", "-q", "--bare", "bare"], cwd=self.tmp, env=self.env, check=True)
        self.shim("gh", GH)
        (self.tmp / "app").write_text("x", encoding="utf-8")
        self.env.pop("PYPI_API_TOKEN", None)
        self.env.update(
            STATE=self.tmp.as_posix(),
            CI_BOT_APP_ID="1",
            CI_BOT_APP_PRIVATE_KEY_PATH=(self.tmp / "app").as_posix(),
        )

    def bootstrap(self, group: str, visibility: str) -> tuple[int, str]:
        script = (ROOT / "scripts" / "bootstrap-repo.sh").as_posix()
        run = subprocess.run(
            [BASH, script, "o/r", group, visibility], cwd=self.tmp, env=self.env, capture_output=True, check=False
        )
        return run.returncode, (run.stdout + run.stderr).decode(errors="replace")

    def test_a_missing_value_stops_before_the_first_change(self) -> None:
        code, log = self.bootstrap("B", "private")
        self.assertNotEqual(code, 0, log)
        self.assertIn("PYPI_API_TOKEN", log)
        self.env["CI_BOT_APP_PRIVATE_KEY_PATH"] += "-missing"
        code, log = self.bootstrap("A", "private")
        self.assertNotEqual(code, 0, log)
        self.assertFalse((self.tmp / "calls").exists(), "gh was called")

    def test_a_wrong_group_or_visibility_stops_before_the_first_change(self) -> None:
        for group, visibility in (("F", "private"), ("b", "private"), ("A", "Public"), ("A", "")):
            with self.subTest(group=group, visibility=visibility):
                code, log = self.bootstrap(group, visibility)
                self.assertNotEqual(code, 0, log)
                self.assertFalse((self.tmp / "calls").exists(), "gh was called")

    def test_secrets_are_there_before_the_first_commit(self) -> None:
        code, log = self.bootstrap("A", "private")
        self.assertEqual(code, 0, log)
        self.assertIn("scaffolded starter bundle", log)
        self.assertEqual((self.tmp / "secrets").read_text(encoding="utf-8").split(), ["early", "early"])
        self.assertEqual(list((self.tmp / "put").iterdir()), [], "a private repo keeps its workflows")

    def test_a_public_repo_gets_workflows_that_can_run_there(self) -> None:
        code, log = self.bootstrap("A", "public")
        self.assertEqual(code, 0, log)
        put = {p.name: p.read_text(encoding="utf-8") for p in (self.tmp / "put").iterdir()}
        merge = yaml.safe_load(put["auto-merge.yml"])
        self.assertEqual(list(merge[True]), ["workflow_run"])
        self.assertEqual(merge[True]["workflow_run"]["types"], ["completed"])
        self.assertIn("auto-merge", merge["jobs"])
        ci = yaml.safe_load(put["ci.yml"])["jobs"]["ci"]["with"]
        self.assertIs(ci["auto-revert"], False)
        self.assertEqual(ci["runner-labels"], '["ubuntu-24.04"]')


if __name__ == "__main__":
    unittest.main()
