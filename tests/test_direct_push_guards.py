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
# waits; `broken`: every question is answered with a server error for so many waits;
# `silent`: commits about which there is never an answer.
FALSE_GITHUB = """(() => {
  const w = JSON.parse(process.env.WORLD);
  const answer = (data) => {
    if (result.waits.length < (w.broken || 0)) throw Object.assign(new Error("HTTP 502"), { status: 502 });
    return { data };
  };
  return { rest: {
    pulls: { async get({ pull_number }) {
      result.calls.push(`#${pull_number}`);
      const pr = (w.pulls || {})[pull_number];
      if (!pr) throw Object.assign(new Error("HTTP 404"), { status: 404 });
      return answer(pr);
    } },
    repos: { async listPullRequestsAssociatedWithCommit({ commit_sha }) {
      result.calls.push(commit_sha);
      if ((w.silent || []).includes(commit_sha)) throw Object.assign(new Error("HTTP 502"), { status: 502 });
      return answer(result.waits.length < (w.linkedAfter || 0) ? [] : (w.linked || {})[commit_sha] || []);
    } },
  } };
})()"""


def pull(base: str, merged_as: str | None = "head") -> dict:
    return {"merged_at": "2026-01-01" if merged_as else None, "merge_commit_sha": merged_as, "base": {"ref": base}}


@unittest.skipUnless(NODE, "node is required")
class AuthorisedPushTests(unittest.TestCase):
    def check(
        self, name: str, message: str, actor: str = "person", commits: tuple[str, ...] = ("head",), **world: object
    ) -> dict:
        job, branch = CHECKS[name]
        context = {
            "eventName": "push",
            "ref": f"refs/heads/{branch}",
            "sha": "head",
            "actor": actor,
            "repo": {"owner": "o", "repo": "r"},
            "payload": {"before": "old", "head_commit": {"message": message}, "commits": [{"id": c} for c in commits]},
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
            self.assertEqual(result["outputs"], {"revert": "true", "before": "old", "before-from-pr": "no"})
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

    def test_revert_says_if_the_commit_before_came_from_a_pull_request(self) -> None:
        name = "Check if push is authorised"
        for case, (answer, world) in {
            "merged": ("yes", {"linked": {"old": [pull("dev")]}}),
            "direct push": ("no", {}),
            "pull request still open": ("no", {"linked": {"old": [pull("dev", None)]}}),
            "no answer": ("unknown", {"silent": ["old"]}),
        }.items():
            with self.subTest(case=case):
                result = self.check(name, "feat: something", **world)
                self.assertEqual((result["failed"], result["threw"]), ([], None))
                self.assertEqual(result["outputs"], {"revert": "true", "before": "old", "before-from-pr": answer})

    def test_goes_on_after_a_short_server_error(self) -> None:
        for name, (_, branch) in CHECKS.items():
            with self.subTest(check=name):
                result = self.check(name, "feat: something (#12)", pulls={"12": pull(branch)}, broken=2)
                self.assert_allowed(name, result)

    def test_large_push_asks_once_about_each_other_commit(self) -> None:
        others = [f"c{n}" for n in range(1, 250)]
        for name, (_, branch) in CHECKS.items():
            with self.subTest(check=name):
                result = self.check(name, "feat: something (#12)", commits=(*others, "head"))
                self.assert_refused(name, result)
                revert = ["old"] if name.startswith("Check") else []
                self.assertEqual(result["calls"], ["#12", "head"] * 5 + others + revert)
                self.assertEqual(result["waits"], [5000] * 4)

                result = self.check(
                    name, "feat: something", commits=(*others, "head"), linked={"c200": [pull(branch)]}, silent=["c7"]
                )
                self.assert_allowed(name, result)
                self.assertEqual(result["calls"], ["head"] * 5 + others[:200])

    def test_no_answer_about_one_of_many_commits_never_reverts(self) -> None:
        others = [f"c{n}" for n in range(1, 250)]
        for name in CHECKS:
            with self.subTest(check=name):
                result = self.check(name, "feat: something", commits=(*others, "head"), silent=["c7"])
                self.assertEqual((result["threw"], result["failed"], result["outputs"]), ("HTTP 502", [], {}))
                self.assertEqual(result["calls"], ["head"] * 5 + others)

    def test_bot_push_is_allowed_without_a_question(self) -> None:
        for name in CHECKS:
            with self.subTest(check=name):
                self.assert_allowed(name, self.check(name, "x", actor="automationnexus-ci-bot[bot]", broken=99))


# Holds one branch, in the file `head`. "merge" in `trouble`: a merge lands right before the
# branch is changed; "errors": the answer is an error in a 200; "broken": no answer at all.
FALSE_GH = """
import json, os, re, sys
from pathlib import Path

sys.stdout.reconfigure(newline="\\n")
head, trouble, args = Path("head"), os.environ["TROUBLE"], sys.argv[1:]
fields = dict(a.split("=", 1) for flag, a in zip(args, args[1:]) if flag in ("-f", "-F", "--field"))
if trouble == "broken":
    sys.exit("HTTP 502: Server Error")
changes = "graphql" in args or "PATCH" in args
if changes and trouble == "merge":
    head.write_text("later-merge")
if not changes:
    print(head.read_text())
elif "PATCH" in args:
    head.write_text(fields["sha"])
else:
    query = re.sub(r"\\$(\\w+)", lambda m: fields.get(m[1], m[0]), fields["query"].split("{", 1)[1])
    update = dict(re.findall(r"(\\w+): ([\\w/-]+)", query))
    assert (update["repositoryId"], update["name"], update["force"]) == ("R_1", "refs/heads/dev", "true"), update
    if trouble == "errors" or update["beforeOid"] != head.read_text():
        print(json.dumps({"data": {"updateRefs": None}, "errors": [{"message": "refused"}]}))
        sys.exit(trouble != "errors")
    head.write_text(update["afterOid"])
    print(json.dumps({"data": {"updateRefs": {"clientMutationId": None}}}))
"""


@unittest.skipUnless(TOOLS, "bash, git and jq are required")
class ForceResetTests(WorkflowScriptCase):
    def reset(self, head: str = "pushed", trouble: str = "", before_from_pr: str = "yes") -> tuple[int, str, str]:
        """Exit code, log, and the commit the branch is at afterwards."""
        (self.tmp / "head").write_text(head, encoding="utf-8")
        (self.tmp / "false_gh.py").write_text(FALSE_GH, encoding="utf-8")
        self.shim("gh", f'exec python3 "{(self.tmp / "false_gh.py").as_posix()}" "$@"')
        values = {
            "steps.token.outputs.token": "token",
            "steps.check.outputs.before": "old",
            "steps.check.outputs.before-from-pr": before_from_pr,
            "github.event.repository.node_id": "R_1",
            "github.ref_name": "dev",
            "github.actor": "person",
        }
        item = step("ci.yml", "auto-revert", "Force-reset branch to pre-push SHA")
        rc, _, log = self.run_script(
            item["run"],
            self.tmp,
            GITHUB_REPOSITORY="o/r",
            GITHUB_SHA="pushed",
            TROUBLE=trouble,
            **{k: values[v.strip("${ }")] for k, v in item["env"].items()},
        )
        return rc, log, (self.tmp / "head").read_text(encoding="utf-8")

    def assert_not_reset(self, result: tuple[int, str, str], head: str) -> None:
        rc, log, after = result
        self.assertEqual((rc, after), (1, head), log)
        self.assertIn("::error::The direct push pushed by person was not taken back", log)
        self.assertIn("revert it by hand", log)

    def test_resets_a_branch_that_is_still_at_the_push(self) -> None:
        rc, log, after = self.reset()
        self.assertEqual((rc, after), (0, "old"), log)

    def test_red_when_the_branch_goes_back_to_an_unreviewed_commit(self) -> None:
        for answer, why in {
            "no": "did not come from a merged pull request either",
            "unknown": "could not be checked",
            "": "could not be checked",
        }.items():
            with self.subTest(answer=answer):
                rc, log, after = self.reset(before_from_pr=answer)
                self.assertEqual((rc, after), (1, "old"), log)
                self.assertIn(f"dev is now at old, and that commit {why}", log)

    def test_keeps_a_merge_that_came_before_the_reset(self) -> None:
        self.assert_not_reset(self.reset(head="later-merge"), "later-merge")

    def test_keeps_a_merge_that_lands_during_the_reset(self) -> None:
        self.assert_not_reset(self.reset(trouble="merge"), "later-merge")

    def test_an_answer_with_errors_or_no_answer_is_red(self) -> None:
        for trouble in ("errors", "broken"):
            with self.subTest(trouble=trouble):
                self.assert_not_reset(self.reset(trouble=trouble), "pushed")


if __name__ == "__main__":
    unittest.main()
