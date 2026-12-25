"""promote-dev-to-main.yml: the wait for dev's CI and the promote script itself."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))

from workflow_script import NODE, ROOT, TOOLS, WorkflowScriptCase, load, run_github_script, step  # noqa: E402

WORKFLOW = "promote-dev-to-main.yml"


class PromoteInputTests(unittest.TestCase):
    def test_wait_input_is_optional_and_keeps_five_minutes(self) -> None:
        workflow = load(WORKFLOW)
        # PyYAML (YAML 1.1) parses the bare key `on` as boolean True.
        spec = workflow[True]["workflow_call"]["inputs"]["dev-ci-wait-minutes"]
        self.assertEqual((spec["type"], spec["default"], spec["required"]), ("number", 5, False))

    def test_job_holds_both_waits(self) -> None:
        self.assertGreaterEqual(load(WORKFLOW)["jobs"]["promote"]["timeout-minutes"], 60 + 60 + 30)


class PromoteCallerTests(unittest.TestCase):
    def test_two_promotes_of_a_repo_never_run_at_once(self) -> None:
        # A promote closes the pull requests of earlier ones; a running one must not lose its own.
        callers = sorted(ROOT.glob("templates/*/.github/workflows/promote-dev-to-main.yml"))
        self.assertTrue(callers)
        for path in callers:
            with self.subTest(caller=path.parts[-4]):
                self.assertEqual(
                    yaml.safe_load(path.read_text(encoding="utf-8")).get("concurrency"),
                    {"group": "promote-dev-to-main", "cancel-in-progress": False},
                )


@unittest.skipUnless(NODE, "node is required")
class DevCiWaitTests(unittest.TestCase):
    def wait(self, minutes: str, green_at: int = 0) -> dict:
        github = """{ rest: { actions: {
          async listRepoWorkflows() { return { data: { workflows: [{ id: 1, path: ".github/workflows/ci.yml" }] } }; },
          async listWorkflowRuns() {
            result.calls.push("runs");
            const done = result.calls.length === GREEN_AT;
            return { data: { workflow_runs: [{ id: 2, status: done ? "completed" : "in_progress", conclusion: done ? "success" : null }] } };
          } } } }""".replace("GREEN_AT", str(green_at))
        script = step(WORKFLOW, "promote", "Require green dev CI")["with"]["script"]
        return run_github_script(script, github, Path.cwd(), DEV_CI_WAIT_MINUTES=minutes)

    def test_tries_follow_the_minutes(self) -> None:
        for minutes, tries in (("5", 20), ("60", 240), ("0", 1), ("", 1)):
            with self.subTest(minutes=minutes):
                result = self.wait(minutes)
                self.assertEqual(len(result["calls"]), tries)
                self.assertEqual(len(result["failed"]), 1)
                self.assertEqual(set(result["waits"]), {15000})

    def test_goes_on_when_the_ci_gets_green(self) -> None:
        result = self.wait("60", green_at=150)
        self.assertEqual((result["failed"], len(result["calls"])), ([], 150))


# Pull requests live as files <number> = "<state> <head>", with " fork" at the end for one from
# a fork. Each `pr merge` takes the next line of merge_plan: ok, conflict (main moved), error,
# error-merged; an empty plan is ok. The files no-list and no-close-<number> make that call fail.
FALSE_GH = r"""
cd "${GH_STATE}"
echo "$*" >> calls
arg() { local want=$1; shift; while [ $# -gt 0 ]; do [ "$1" = "$want" ] && { echo "$2"; return; }; shift; done; }
remote() { git --git-dir "${ORIGIN}" "$@"; }
case "$1 $2" in
  "api repos/o/r/compare/main...dev") echo 1 ;;
  "api repos/o/.github/dispatches") ;;
  "api repos/o/r/actions/runs")
    status=completed; [ "$(grep -c actions/runs calls)" -ge "${CI_GREEN_AT}" ] || status=in_progress
    echo '[{"path":".github/workflows/ci.yml","status":"'$status'","conclusion":"success"}]' ;;
  "pr create")
    n=$(( $(ls | grep -c '^[0-9]*$') + 1 ))
    echo "OPEN $(arg --head "$@")" > "$n" ;;
  "pr list")
    head=$(arg --head "$@")
    if [ -z "$head" ]; then
      [ ! -e no-list ] || { echo "HTTP 502: Server Error" >&2; exit 1; }
      for f in $(ls | grep '^[0-9]*$'); do
        read -r state name fork < "$f"
        [ "$state" != OPEN ] || printf '{"number":%s,"headRefName":"%s","isCrossRepository":%s}' \
          "$f" "$name" "$([ -n "$fork" ] && echo true || echo false)"
      done | jq -s . | jq -r "$(arg --jq "$@")"
      exit
    fi
    for f in $(ls | grep '^[0-9]*$'); do [ "$(cat "$f")" = "OPEN ${head}" ] && echo "$f"; done; true ;;
  "pr view")
    read -r state head < "$3"
    mergeable=MERGEABLE; [ -e "conflict-$3" ] && mergeable=CONFLICTING
    printf '{"state":"%s","mergeable":"%s","headRefOid":"abc"}' "$state" "$mergeable" | jq -r "$(arg --jq "$@")" ;;
  "pr close")
    [ ! -e "no-close-$3" ] || { echo "HTTP 502: Server Error" >&2; exit 1; }
    read -r state head < "$3"
    echo "CLOSED $head" > "$3"; remote update-ref -d "refs/heads/$head" ;;
  "pr merge")
    read -r state head < "$3"
    plan=$(head -n 1 merge_plan); sed -i 1d merge_plan
    case "${plan:-ok}" in
      conflict)
        remote update-ref refs/heads/main refs/heads/moved
        touch "conflict-$3"
        echo "X Pull request o/r#$3 is not mergeable: the merge commit cannot be cleanly created." >&2; exit 1 ;;
      error) echo "HTTP 502: Server Error" >&2; exit 1 ;;
    esac
    remote update-ref refs/heads/main "refs/heads/$head"
    echo "MERGED $head" > "$3"
    [ "$plan" != error-merged ] || { echo "HTTP 502: Server Error" >&2; exit 1; } ;;
  *) echo "unexpected: $*" >&2; exit 9 ;;
esac
"""


@unittest.skipUnless(TOOLS, "bash, git and jq are required")
class PromoteScriptTests(WorkflowScriptCase):
    """Runs the job's `run:` steps in order, in a real clone, against a false gh."""

    def setUp(self) -> None:
        super().setUp()
        self.origin, self.work, self.state = (self.tmp / n for n in ("origin.git", "work", "gh"))
        self.state.mkdir()
        self.shim("gh", FALSE_GH)
        self.git("init", "-q", "--bare", "-b", "main", str(self.origin), cwd=self.tmp)
        self.git("init", "-q", "-b", "main", str(self.work), cwd=self.tmp)
        self.git("remote", "add", "origin", str(self.origin))
        self.commit("VERSION", "1.2.3\n")
        self.git("tag", "v1.2.3")
        self.git("checkout", "-q", "-b", "dev")
        self.commit("feature.txt", "new\n")
        self.git("checkout", "-q", "-b", "moved", "main")
        self.commit("hotfix.txt", "made on main during the promote\n")
        self.git("push", "-q", "origin", "main", "dev", "moved", "--tags")
        self.git("checkout", "-q", "dev")
        tools = self.work / ".promotion-workflow-tools-77"
        shutil.copytree(ROOT / "scripts", tools / "scripts", ignore=shutil.ignore_patterns("__pycache__"))

    def git(self, *args: str, cwd: Path | None = None) -> str:
        return subprocess.run(
            ["git", *args], cwd=cwd or self.work, env=self.env, capture_output=True, text=True, check=True
        ).stdout

    def commit(self, path: str, content: str) -> None:
        (self.work / path).write_text(content, encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", path)

    def promote(self, *plan: str, token_age: int = 0, ci_green_at: int = 1, **inputs: str) -> tuple[int, str]:
        (self.state / "merge_plan").write_text("".join(f"{p}\n" for p in plan), encoding="utf-8", newline="\n")
        runner_temp = self.tmp / "runner_temp"
        runner_temp.mkdir()
        values = {
            "github.repository": "o/r",
            "github.run_id": "77",
            "runner.temp": runner_temp.as_posix(),
            "inputs.exclude-paths": "",
            "inputs.strip-dev-only-paths": "false",
            "inputs.bump-type": inputs.get("bump_type", "patch"),
            "inputs.version-file": "VERSION",
        }

        def render(text: str) -> str:
            return re.sub(r"\$\{\{\s*([\w.-]+)\s*\}\}", lambda m: values.get(m.group(1), "token"), text)

        log = ""
        for item in load(WORKFLOW)["jobs"]["promote"]["steps"]:
            if "run" not in item:
                continue
            rc, outputs, text = self.run_script(
                render(item["run"]),
                self.work,
                GITHUB_RUN_ID="77",
                GITHUB_RUN_ATTEMPT="2",
                RUNNER_TEMP=runner_temp.as_posix(),
                GH_STATE=self.state.as_posix(),
                ORIGIN=self.origin.as_posix(),
                CI_GREEN_AT=str(ci_green_at),
                **{k: render(str(v)) for k, v in (item.get("env") or {}).items()},
            )
            log += text
            if rc:
                return rc, log
            if "minted_at" in outputs:
                self.assertAlmostEqual(int(outputs["minted_at"]), time.time(), delta=60)
                values["steps.token-age.outputs.minted_at"] = str(int(outputs["minted_at"]) - token_age)
        return 0, log

    def pull_requests(self) -> list[tuple[str, ...]]:
        files = sorted((p for p in self.state.iterdir() if p.name.isdigit()), key=lambda p: int(p.name))
        return [tuple(p.read_text(encoding="utf-8").split()) for p in files]

    def on_main(self) -> list[str]:
        return self.git("ls-tree", "--name-only", "main", cwd=self.origin).split()

    def branches(self) -> list[str]:
        return self.git("branch", "--format=%(refname:short)", cwd=self.origin).split()

    def calls(self, start: str) -> int:
        return sum(c.startswith(start) for c in (self.state / "calls").read_text(encoding="utf-8").splitlines())

    def test_plain_promote_merges_without_the_helper(self) -> None:
        rc, log = self.promote()
        self.assertEqual(rc, 0, log)
        self.assertEqual(self.pull_requests(), [("MERGED", "sync/publish-main-promote-77-2-1")])
        self.assertEqual(self.on_main(), ["VERSION", "feature.txt"])
        self.assertEqual(self.git("show", "main:VERSION", cwd=self.origin), "1.2.4\n")

    def left_open(self, *pull_requests: str) -> None:
        for number, text in enumerate(pull_requests, 1):
            (self.state / str(number)).write_text(f"OPEN {text}\n", encoding="utf-8", newline="\n")
            self.git("push", "-q", "origin", f"main:refs/heads/{text.split()[0]}")

    def test_closes_what_an_earlier_promote_left_open(self) -> None:
        old = "sync/publish-main-promote-55-1-1"
        others = ("sync/publish-main-promote-66-1-1 fork", "sync/publish-main-addon", "topic")
        self.left_open(old, *others)
        rc, log = self.promote()
        self.assertEqual(rc, 0, log)
        self.assertEqual(
            self.pull_requests(),
            [("CLOSED", old), *(("OPEN", *o.split()) for o in others), ("MERGED", "sync/publish-main-promote-77-2-1")],
        )
        calls = (self.state / "calls").read_text(encoding="utf-8")
        self.assertIn("pr close 1 --repo o/r --delete-branch", calls)
        self.assertIn("pr list --repo o/r --base main --state open --limit", calls)
        self.assertNotIn(old, self.branches())

    def test_an_old_pull_request_that_stays_open_does_not_stop_the_promote(self) -> None:
        for trouble, warning in {
            "no-close-1": "::warning::Could not close #1; close it by hand.",
            "no-list": "::warning::Could not look for pull requests an earlier promote left open.",
        }.items():
            with self.subTest(trouble=trouble):
                if trouble == "no-list":
                    self.setUp()
                self.left_open("sync/publish-main-promote-55-1-1")
                (self.state / trouble).touch()
                rc, log = self.promote()
                self.assertEqual(rc, 0, log)
                self.assertIn(warning, log)
                self.assertEqual([state for state, _ in self.pull_requests()], ["OPEN", "MERGED"])

    def test_second_round_after_main_moved(self) -> None:
        rc, log = self.promote("conflict", "ok")
        self.assertEqual(rc, 0, log)
        self.assertEqual(
            self.pull_requests(),
            [("CLOSED", "sync/publish-main-promote-77-2-1"), ("MERGED", "sync/publish-main-promote-77-2-2")],
        )
        self.assertEqual(self.on_main(), ["VERSION", "feature.txt", "hotfix.txt"])

    def test_no_new_round_with_an_old_token(self) -> None:
        rc, log = self.promote("conflict", token_age=1200)
        self.assertEqual(rc, 1, log)
        self.assertIn("::error::main moved, start a new promote.", log)
        self.assertEqual([state for state, _ in self.pull_requests()], ["CLOSED"])
        self.assertEqual(self.branches(), ["dev", "main", "moved"])

    def test_wait_for_the_ci_ends_before_the_token_does(self) -> None:
        # The false sleep takes no time, so the false clock adds what was slept.
        sleeps = (self.tmp / "sleeps").as_posix()
        real = Path(shutil.which("date", path=self.env["PATH"]) or "date").as_posix()
        self.shim(
            "date",
            f'now=$("{real}" "$@"); [ "$1" = +%s ] || {{ echo "$now"; exit; }}\n'
            f'while read -r s; do now=$((now + s)); done < <(cat "{sleeps}" 2>/dev/null); echo "$now"',
        )
        rc, log = self.promote(token_age=45 * 60, ci_green_at=999)
        self.assertEqual(rc, 1, log)
        self.assertIn("When that CI is green, merge #1 by hand, or start a new promote.", log)
        self.assertAlmostEqual(len(self.sleeps()), 10 * 2, delta=2)  # 10 minutes, one try every 30 seconds
        self.assertEqual(self.calls("pr merge"), 0)

    def test_waits_until_the_ci_is_green(self) -> None:
        rc, log = self.promote(ci_green_at=3)
        self.assertEqual(rc, 0, log)
        self.assertEqual(self.sleeps(), ["30", "30"])

    def test_three_rounds_at_most_and_nothing_is_left_open(self) -> None:
        rc, log = self.promote("conflict", "conflict", "conflict")
        self.assertEqual(rc, 1, log)
        self.assertIn("::error::main moved, start a new promote.", log)
        self.assertEqual([state for state, _ in self.pull_requests()], ["CLOSED"] * 3)

    def test_merge_is_tried_again_after_a_server_error(self) -> None:
        rc, log = self.promote("error", "error", "ok")
        self.assertEqual(rc, 0, log)
        self.assertEqual(self.sleeps(), ["20", "20"])
        self.assertEqual([state for state, _ in self.pull_requests()], ["MERGED"])

    def test_error_answer_of_a_merge_that_went_through(self) -> None:
        rc, log = self.promote("error-merged")
        self.assertEqual(rc, 0, log)
        self.assertEqual(self.calls("pr merge"), 1)
        self.assertEqual(self.calls("api repos/o/.github/dispatches"), 2)

    def test_gives_up_after_three_server_errors(self) -> None:
        rc, log = self.promote("error", "error", "error")
        self.assertEqual(rc, 1, log)
        self.assertEqual(self.calls("pr merge"), 3)
        self.assertIn("::error::Failed to merge promotion PR", log)

    def test_dev_is_never_closed_or_deleted(self) -> None:
        rc, log = self.promote("conflict", bump_type="none")
        self.assertEqual(rc, 1, log)
        self.assertEqual(self.pull_requests(), [("OPEN", "dev")])
        self.assertIn("dev", self.branches())


if __name__ == "__main__":
    unittest.main()
