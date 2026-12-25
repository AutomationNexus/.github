"""ci.yml: which pushes to dev and main count as a merged pull request, and the auto-revert."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from workflow_script import NODE, TOOLS, WorkflowScriptCase, run_github_script, step  # noqa: E402

CHECKS = {
    "Guard Dev Direct Push": ("guards", "dev"),
    "Guard Main Direct Push": ("guards", "main"),
    "Check if push is authorised": ("auto-revert", "dev"),
}
# `pulls`: number -> pull request; `linked`: commit -> pull requests, known after `linkedAfter`
# waits; `broken`: every question is answered with a server error for so many waits.
FALSE_GITHUB = """(() => {
  const w = JSON.parse(process.env.WORLD);
  const answer = (data) => {
    if (result.waits.length < (w.broken || 0)) throw Object.assign(new Error("HTTP 502"), { status: 502 });
    return { data };
  };
  return { rest: {
    pulls: { async get({ pull_number }) {
      const pr = (w.pulls || {})[pull_number];
      if (!pr) throw Object.assign(new Error("HTTP 404"), { status: 404 });
      return answer(pr);
    } },
    repos: { async listPullRequestsAssociatedWithCommit({ commit_sha }) {
      return answer(result.waits.length < (w.linkedAfter || 0) ? [] : (w.linked || {})[commit_sha] || []);
    } },
  } };
})()"""


def pull(base: str, merged_as: str | None = "head") -> dict:
    return {"merged_at": "2026-01-01" if merged_as else None, "merge_commit_sha": merged_as, "base": {"ref": base}}


@unittest.skipUnless(NODE, "node is required")
class AuthorisedPushTests(unittest.TestCase):
    def check(self, name: str, message: str, actor: str = "person", **world: object) -> dict:
        job, branch = CHECKS[name]
        context = {
            "eventName": "push",
            "ref": f"refs/heads/{branch}",
            "sha": "head",
            "actor": actor,
            "repo": {"owner": "o", "repo": "r"},
            "payload": {"before": "old", "head_commit": {"message": message}, "commits": [{"id": "head"}]},
        }
        script = step("ci.yml", job, name)["with"]["script"]
        return run_github_script(
            script, FALSE_GITHUB, Path.cwd(), CONTEXT=json.dumps(context), WORLD=json.dumps(world)
        )

    def assert_allowed(self, name: str, result: dict) -> None:
        self.assertEqual((result["failed"], result["threw"]), ([], None))
        if name.startswith("Check"):
            self.assertEqual(result["outputs"], {"revert": "false"})

    def assert_refused(self, name: str, result: dict) -> None:
        self.assertIsNone(result["threw"])
        if name.startswith("Check"):
            self.assertEqual(result["outputs"], {"revert": "true", "before": "old"})
        else:
            self.assertEqual(len(result["failed"]), 1)

    def test_merged_pull_request_in_the_title(self) -> None:
        for name, (_, branch) in CHECKS.items():
            for title in ("Merge pull request #12 from o/topic", "feat: something (#12)", 'Revert "x (#3)" (#12)'):
                with self.subTest(check=name, title=title):
                    result = self.check(name, title, pulls={"12": pull(branch)})
                    self.assert_allowed(name, result)
                    self.assertEqual(result["waits"], [])

    def test_number_that_did_not_merge_this_push_is_refused(self) -> None:
        for name, (_, branch) in CHECKS.items():
            for case, pulls in {
                "no such pull request": {},
                "still open": {"12": pull(branch, None)},
                "merged as another commit": {"12": pull(branch, "earlier")},
                "merged into another branch": {"12": pull("topic")},
            }.items():
                with self.subTest(check=name, case=case):
                    result = self.check(name, "fix: something (#12)", pulls=pulls)
                    self.assert_refused(name, result)
                    self.assertEqual(result["waits"], [5000] * 4)

    def test_number_below_the_title_does_not_count(self) -> None:
        for name, (_, branch) in CHECKS.items():
            with self.subTest(check=name):
                result = self.check(name, "fix: something\n\n(#12)", pulls={"12": pull(branch)})
                self.assert_refused(name, result)

    def test_waits_until_github_has_linked_the_commit(self) -> None:
        for name, (_, branch) in CHECKS.items():
            with self.subTest(check=name):
                result = self.check(name, "feat: something", linked={"head": [pull(branch)]}, linkedAfter=4)
                self.assert_allowed(name, result)

    def test_no_answer_never_reverts(self) -> None:
        for name in CHECKS:
            with self.subTest(check=name):
                result = self.check(name, "feat: something", broken=99)
                self.assertEqual((result["threw"], result["outputs"]), ("HTTP 502", {}))
                self.assertEqual(result["waits"], [5000] * 4)

    def test_goes_on_after_a_short_server_error(self) -> None:
        for name, (_, branch) in CHECKS.items():
            with self.subTest(check=name):
                result = self.check(name, "feat: something (#12)", pulls={"12": pull(branch)}, broken=2)
                self.assert_allowed(name, result)

    def test_bot_push_is_allowed_without_a_question(self) -> None:
        for name in CHECKS:
            with self.subTest(check=name):
                self.assert_allowed(name, self.check(name, "x", actor="automationnexus-ci-bot[bot]", broken=99))


@unittest.skipUnless(TOOLS, "bash, git and jq are required")
class ForceResetTests(WorkflowScriptCase):
    def reset(self, head: str) -> tuple[int, str, str]:
        calls = self.tmp / "calls"
        calls.write_text("", encoding="utf-8")
        self.shim("gh", f'echo "$*" >> "{calls.as_posix()}"; case "$*" in *PATCH*) ;; *) {head} ;; esac')
        script = step("ci.yml", "auto-revert", "Force-reset branch to pre-push SHA")["run"]
        rc, _, log = self.run_script(
            script.replace("${{ github.repository }}", "o/r"),
            self.tmp,
            GITHUB_REPOSITORY="o/r",
            GITHUB_SHA="pushed",
            BEFORE="old",
            BRANCH="dev",
            ACTOR="person",
        )
        return rc, log, calls.read_text(encoding="utf-8")

    def test_resets_a_branch_that_is_still_at_the_push(self) -> None:
        rc, log, calls = self.reset("echo pushed")
        self.assertEqual(rc, 0, log)
        self.assertIn("repos/o/r/git/refs/heads/dev --method PATCH --field sha=old --field force=true", calls)

    def test_never_resets_a_branch_that_moved_or_cannot_be_read(self) -> None:
        for head in ("echo later-merge", "exit 1"):
            with self.subTest(head=head):
                rc, log, calls = self.reset(head)
                self.assertNotEqual(rc, 0)
                self.assertNotIn("PATCH", calls)
                if head != "exit 1":
                    self.assertIn("has moved to later-merge, revert by hand", log)


if __name__ == "__main__":
    unittest.main()
