"""Scenario fixtures for the AI/human governance orchestration model (plan Sec 13).

Each test asserts routing, required agents, sequencing, confirmation points, and
expected artifacts for one realistic task shape against the real, committed
governance/registry.yml and canonical docs -- structurally, read-only. No agent is
dispatched, no branch is touched, no GitHub call is made.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
VALIDATOR_PATH = REPO_ROOT / "scripts" / "validate-governance.py"
EXECUTE_MD = REPO_ROOT / "templates" / "_shared" / ".claude" / "commands" / "execute.md"
SHARED_CLAUDE_TEMPLATE = REPO_ROOT / "templates" / "_shared" / "CLAUDE.md.template"
WORKSPACE_CLAUDE = REPO_ROOT / "workspace" / "CLAUDE.md"

OWN_WORKTREE_RULE = (
    "Once its pull request is merged, remove the worktree you made in this session with `git worktree remove`, "
    "never with `--force`. Git deletes ignored files without a word, so look first: `git status --short --ignored`, "
    "and `find . -mindepth 2 -name .git` for nested repositories or worktrees. Ignored things you built yourself "
    "(`node_modules`, `.venv`, caches) may go. If there is anything else you did not create in this session, or git "
    "refuses, keep the worktree and report it."
)
READ_ONLY_WORKTREE_RULE = "You are read-only: never remove a worktree or any other leftover."

# The full text of what moved out of workspace/CLAUDE.md. Change it here together with the file.
DISPATCH_TEXT = (
    "1. **Classify and route.** Identify the request type and route it: status → `org-inspector` "
    "(`/org-status`); delivery-board snapshot → `org-inspector` (`/board-status`); cross-repo "
    "design → `chief-architect` (`/dispatch`); release/promote → `release-manager` (`/promote`); "
    "security → `security-officer` (`/org-audit`); new repo → `chief-architect` (`/new-repo`). "
    "**Platform-desk work** — `.github` internals (`platform-engineer`), workspace refresh "
    "(`/sync-workspace`) and leftover cleanup (`/clean-workspace`) — is not an org-tier job: emit "
    "a handoff to a session opened at `platform/`, where those agents and commands load.",
    "2. **Refresh state.** Before planning or acting, capture local branch/dirty state and live "
    'PR/workflow/ruleset state for every affected repo — see "Concurrent-agent protocol" and the '
    '"Emergency / doubt checklist" in `CLAUDE.md`. A `cancelled` run is ambiguous until you check '
    "for a resulting PR/tag; don't assume it did nothing.",
    "3. **Build the dependency graph.** Shared-workflow/canonical `.github` changes land first; "
    "consumers follow; workspace/template propagation "
    "(`sync-workspace.sh`/`sync-shared-claude.sh`) only happens after the canonical change "
    "merges.",
    "4. **Delegate bounded work.** Every org-agent assignment names scope, inputs, allowed "
    "actions, output format, dependencies, and completion criteria. No agent expands its own "
    "scope or performs an outward-facing action that was delegated only as research — see "
    '"Unified authority and confirmation" in `CLAUDE.md`.',
    "5. **Produce repo handoffs.** Repo-tier agents are location-bound and cannot be spawned from "
    "the root — emit a handoff brief per affected repo instead (below).",
    "6. **Collect handbacks.** Require each repo session to return the handback packet (below) "
    "before treating that repo's slice as done.",
    "7. **Close out from live evidence.** Re-check PR/check/release state before declaring the "
    "cross-repo task complete; record unresolved blockers and `permission-limited` checks "
    "explicitly rather than omitting them.",
    "- repository and execution order relative to other repos in this task;",
    "- goal, non-goals, starting/target branch;",
    "- likely paths and relevant `CLAUDE.md` constraints;",
    '- required repo agents/commands and risk track (see "Repo-tier standard" in `CLAUDE.md`);',
    "- shared-workflow/template dependencies this repo's change relies on;",
    "- file ownership and forbidden overlap (when more than one repo/agent touches related "
    "paths);",
    "- permission/secret constraints;",
    "- review, security, QA, runtime, and rollback requirements;",
    "- expected PR target, release/version impact, and escalation triggers;",
    "- the required handback fields (below) — restated so the repo session knows what it must "
    "return.",
    "- repo, branch, PR, commits, files changed;",
    '- tests/QA/runtime verification, with pass/fail evidence — not just "ran QA";',
    "- review/security disposition;",
    "- deviations from the brief and any integration conflicts found;",
    "- open risks, follow-up work, and any promote/release/admin action still required.",
    "- assignment ID (a short label the invoking session can match request→result by) and the "
    "parent task it serves;",
    "- scope completed **and** scope not attempted — state the latter explicitly; \"didn't get to "
    'X" is a result, not a caveat to bury in a footnote;',
    "- findings or changes, with file:line or file/path evidence — no unsupported claims;",
    "- assumptions made and any contracts affected (API/schema/workflow/shared file);",
    "- validation run and validation explicitly omitted, and why;",
    "- blockers, risks, a confidence level, and the recommended next recipient (main session, a "
    "specific peer agent, or human);",
    "- state-changing actions actually performed — normally **none** for research/review agents "
    "(`architect`, `reviewer`, `security-auditor`, `qa-gatekeeper`, `org-inspector`, "
    "`security-officer`, `chief-architect`). A non-empty list here from an agent whose "
    "`mutation_class`/`confirmation_class` in `governance/registry.yml` is `read-only` is itself "
    "a defect to report up, not something to silently accept.",
)
VERSIONING_TEXT = (
    "- Source of truth: the latest `vX.Y.Z` git tag reachable on `main`. Fallback: the repo's "
    "version source below; then `0.0.0` for a first-ever release.",
    "- **patch**: `Z += 1`, wrapping: once `Z` would exceed `99`, `Y += 1` and `Z` resets to `1`.",
    "- **minor**: `Y += 1`, `Z` resets to `1`.",
    "- **major**: `X += 1`, `Y` and `Z` reset to `1`.",
    "- **pyproject-scoped** (the default): `bump-type` alone. The version is read from and "
    "written to `[project].version` in `pyproject.toml` on the promote branch, and `release.yml` "
    "/ `release-docker.yml` / `release-pypi.yml` take the release tag from that field on a `main` "
    "push. Scope: MediaRefinery, Uploadarr, Memberarr.",
    "- **StackHull** uses the same promote workflow with `bump-type: none`, so no version is "
    "computed. A pull request on `dev` prepares the release first (version, release notes, "
    "changelog), the promote carries it to `main` as it is, and a human then pushes the `vX.Y.Z` "
    "tag that starts its repo-local `release.yml`. Never use `patch`, `minor` or `major` there: "
    "they count from the last tag and would overwrite a prepared minor or major version.",
    "- **version-file-scoped**: `bump-type` plus the `version-file` input (e.g. `VERSION`), a "
    "bare `X.Y.Z` file for a repo with no Python package. `promote-reconcile.py` creates the file "
    "if it does not exist, with the same math and the same `0.0.0` seeding, so nothing is seeded "
    "by hand. `release-tag.yml` reads the file on a `main` push and cuts the `vX.Y.Z` tag and "
    "GitHub Release (no build or publish job). Scope: HomeAssistant, MikroTik_Systems, "
    "Proxmox_Systems.",
)


def _load_validator_module() -> Any:
    # scripts/validate-governance.py has a hyphen in its filename, so it can't be
    # imported normally -- load it by path instead of duplicating its parsing logic.
    spec = importlib.util.spec_from_file_location("validate_governance", VALIDATOR_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


VALIDATOR = _load_validator_module()


class GovernanceScenarioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.registry: dict[str, Any] = VALIDATOR.load_yaml(VALIDATOR.REGISTRY_PATH)
        cls.repos_by_name = {r["repo"]: r for r in cls.registry["repositories"]}
        cls.org_commands_by_name = {c["name"]: c for c in cls.registry["org_commands"]}
        cls.desk_commands_by_name = {
            c["name"]: (d["id"], c)
            for d in cls.registry["domains"]
            for c in d.get("desk_commands", [])
        }
        cls.repo_core_team_names = {a["name"] for a in cls.registry["repo_core_team"]}
        cls.repo_core_commands_by_name = {c["name"]: c for c in cls.registry["repo_core_commands"]}
        cls.exceptions_by_id = {e["id"]: e for e in cls.registry["exceptions"]}

    def repo_roster(self, repo_name: str) -> set[str]:
        repo = self.repos_by_name[repo_name]
        return (
            self.repo_core_team_names
            | set(repo.get("domain_agents") or [])
            | set(repo.get("extra_qa_gates") or [])
        )

    # 1. Trivial repo fix -----------------------------------------------------
    def test_trivial_repo_fix_routes_track_a(self) -> None:
        cmd = self.repo_core_commands_by_name["/execute"]
        self.assertIn("A", cmd["risk_tracks"])
        self.assertEqual(cmd["owner"], "main-session")
        self.assertEqual(cmd["confirmation_class"], "repo-write")
        self.assertIn("pr", cmd["outputs"])
        # Track A's only mandatory role is the shared QA gate -- no domain dispatch.
        self.assertIn("qa-gatekeeper", self.repo_roster("StackHull"))
        execute_doc = EXECUTE_MD.read_text(encoding="utf-8")
        self.assertIn("Track A", execute_doc)
        self.assertIn("Skip steps 2 and 4", execute_doc)
        template_doc = SHARED_CLAUDE_TEMPLATE.read_text(encoding="utf-8")
        self.assertIn("No subagent dispatch beyond QA", template_doc)

    # 2. Multi-domain repo feature ---------------------------------------------
    def test_multi_domain_feature_routes_track_c_full_roster(self) -> None:
        cmd = self.repo_core_commands_by_name["/execute"]
        self.assertIn("C", cmd["risk_tracks"])
        # ModelDeck was the only live repo exercising Track C; it was retired 2026-11-30.
        # The routing contract itself must still exist for the next multi-domain repo.
        execute_doc = EXECUTE_MD.read_text(encoding="utf-8")
        self.assertIn("Track C", execute_doc)
        self.assertIn("dispatch `architect` first", execute_doc)
        template_doc = SHARED_CLAUDE_TEMPLATE.read_text(encoding="utf-8")
        self.assertIn("Track C", template_doc)

    # 3. Shared-workflow + two-consumer rollout --------------------------------
    def test_shared_workflow_rollout_routes_through_dispatch_to_consumers(self) -> None:
        dispatch = self.org_commands_by_name["/dispatch"]
        self.assertEqual(dispatch["owner"], "chief-architect")
        self.assertEqual(dispatch.get("handoff_handback"), "required")
        self.assertIn("handoff-brief", dispatch["outputs"])
        self.assertEqual(self.repos_by_name[".github"]["sync_role"], "canonical-source")
        for consumer in ("MediaRefinery", "Uploadarr"):
            repo = self.repos_by_name[consumer]
            self.assertEqual(repo["sync_role"], "consumer")
            self.assertEqual(repo["team_policy"], "full-core")

    # 4. Security-sensitive workflow change ------------------------------------
    def test_security_sensitive_workflow_change_requires_security_auditor(self) -> None:
        self.assertIn("security-auditor", self.repo_core_team_names)
        meta = self.repos_by_name[".github"]
        self.assertEqual(meta["team_policy"], "meta-core")
        self.assertIn("workflow-engineer", meta["domain_agents"])
        execute_doc = EXECUTE_MD.read_text(encoding="utf-8")
        self.assertIn("also dispatch `security-auditor`", execute_doc)
        self.assertIn("workflows", execute_doc)

    # 5. Promote operation ------------------------------------------------------
    def test_promote_operation_requires_human_confirmation(self) -> None:
        release = self.repo_core_commands_by_name["/release"]
        self.assertEqual(release["risk_tracks"], ["D"])
        self.assertEqual(release["confirmation_class"], "human-confirmation-required")
        self.assertEqual(release["owner"], "main-session")
        self.assertIn("gate-by-gate-status", release["outputs"])
        promote = self.org_commands_by_name["/promote"]
        self.assertEqual(promote["owner"], "release-manager")
        self.assertEqual(promote["confirmation_class"], "human-confirmation-required")
        self.assertIn("gate-by-gate-status", promote["outputs"])

    # 6. New-repo scaffold (no live template repos) -------------------------------
    def test_new_repo_scaffolds_from_bundles_not_template_repos(self) -> None:
        self.assertNotIn("/sync-templates", self.org_commands_by_name)
        self.assertNotIn("/sync-templates", self.desk_commands_by_name)
        self.assertNotIn("sync-templates-direct-push", self.exceptions_by_id)
        self.assertFalse(any(r["class"] == "template" for r in self.registry["repositories"]))
        self.assertFalse(any(r["repo"].startswith("template-") for r in self.registry["repositories"]))
        new_repo = self.org_commands_by_name["/new-repo"]
        self.assertEqual(new_repo["owner"], "chief-architect")
        self.assertEqual(new_repo["confirmation_class"], "human-confirmation-required")
        for script in ("compose-template.sh", "bootstrap-repo.sh"):
            self.assertTrue((REPO_ROOT / "scripts" / script).is_file(), script)
        self.assertFalse((REPO_ROOT / "scripts" / "sync-templates.sh").exists())

    # 7. Collision with dirty work -------------------------------------------------
    def test_collision_protocol_is_documented_and_inherited(self) -> None:
        workspace_doc = WORKSPACE_CLAUDE.read_text(encoding="utf-8").lower()
        self.assertIn("mandatory collision protocol", workspace_doc)
        template_doc = SHARED_CLAUDE_TEMPLATE.read_text(encoding="utf-8").lower()
        self.assertIn("mandatory collision protocol", template_doc)
        self.assertIn("worktree", template_doc)

    def test_every_cleanup_rule_fits_the_agent_that_reads_it(self) -> None:
        # The rule is copied into many agent and template files. Every copy keeps the ban on touching
        # another session's state. A writer also learns how to remove its own worktree without
        # losing ignored files; a read-only agent learns that it removes nothing.
        read_only: dict[str, bool] = {}

        def collect(node: Any) -> None:
            if isinstance(node, dict):
                if "mutation_class" in node and "name" in node:
                    read_only[node["name"]] = node["mutation_class"] == "read-only"
                node = list(node.values())
            if isinstance(node, list):
                for item in node:
                    collect(item)

        collect(self.registry)
        copies = [
            path for folder in (".claude", "templates", "workspace")
            for path in sorted((REPO_ROOT / folder).rglob("*.md*"))
            if "# Workspace and worktree hygiene" in path.read_text(encoding="utf-8")
        ]
        # A copy that lost its heading would drop out silently, so the number is fixed.
        self.assertEqual(len(copies), 25, [path.relative_to(REPO_ROOT).as_posix() for path in copies])
        kinds = {True: 0, False: 0}
        for path in copies:
            text = " ".join(path.read_text(encoding="utf-8").split())
            is_read_only = path.parent.name == "agents" and read_only.get(path.stem, False)
            kinds[is_read_only] += 1
            with self.subTest(path=path.relative_to(REPO_ROOT).as_posix()):
                self.assertIn("Never run ad-hoc cleanup of another session's state (`git worktree remove`, "
                              "`git clean`, `rm -rf`, force checkout).", text)
                self.assertIn("disposable only once its branch is merged", text)
                self.assertIn("repo clones (in domain folders) + `_worktrees/` + `.claude/` + `CLAUDE.md`", text)
                self.assertEqual(is_read_only, READ_ONLY_WORKTREE_RULE in text)
                self.assertEqual(not is_read_only, OWN_WORKTREE_RULE in text)
        self.assertEqual(kinds, {True: 16, False: 9})

    def test_git_removes_ignored_files_without_refusing(self) -> None:
        # The reason for the look before `git worktree remove`, and proof that the two commands
        # in the rule find what git would delete.
        def git(*args: str, cwd: Path) -> str:
            return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout

        with tempfile.TemporaryDirectory() as tmp:
            clone, tree = Path(tmp) / "clone", Path(tmp) / "tree"
            clone.mkdir()
            git("init", "-q", cwd=clone)
            (clone / ".gitignore").write_text("local/\nnotes.local\n", encoding="utf-8")
            git("add", ".", cwd=clone)
            git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "start", cwd=clone)
            git("worktree", "add", "-q", str(tree), "-b", "work", cwd=clone)
            (tree / "notes.local").write_text("not in git", encoding="utf-8")
            (tree / "local" / "nested").mkdir(parents=True)
            git("init", "-q", cwd=tree / "local" / "nested")
            self.assertEqual(git("status", "--short", cwd=tree), "")
            self.assertIn("!! notes.local", git("status", "--short", "--ignored", cwd=tree))
            self.assertEqual([p.relative_to(tree).as_posix() for p in tree.rglob(".git") if p.parent != tree],
                             ["local/nested/.git"])
            git("worktree", "remove", str(tree), cwd=clone)
            self.assertFalse(tree.exists())

    def test_stackhull_version_is_prepared_and_promoted_without_a_bump(self) -> None:
        # The default `patch` counts from the last tag and would overwrite a prepared version.
        for name in ("workspace/CLAUDE.md", "README.md", "workspace/domains/apps/CLAUDE.md",
                     "workspace/.claude/agents/release-manager.md", "workspace/.claude/commands/promote.md"):
            text = " ".join((REPO_ROOT / name).read_text(encoding="utf-8").split())
            with self.subTest(path=name):
                self.assertRegex(text, r"bump-type(: |=)none")
                self.assertNotRegex(text, r"Memberarr(,| /) StackHull (\(all )?(are )?pyproject")
                self.assertNotIn("MediaRefinery, Uploadarr, Memberarr, StackHull", text)
        self.assertIn("bump-type: none", self.repos_by_name["StackHull"]["notes"])

    def test_always_loaded_file_keeps_the_safety_rules(self) -> None:
        # workspace/CLAUDE.md is the only file every session of every repo loads. A procedure may
        # move out of it, a safety rule may not.
        text = " ".join(WORKSPACE_CLAUDE.read_text(encoding="utf-8").split())
        for rule in (
            "**Never push directly to `dev` or `main`** (or `master` in `.github`)",
            "never a one-off fork/inline copy in the consumer repo",
            "a shared token is never redefined in a consumer",
            "**Never hand-edit a version in `pyproject.toml` or `VERSION`** — both are fully automated, except in StackHull.",
            "Never `patch`, `minor` or `major` there",
            "not from the accessibility gate",
            "**Never trust a stale view of a repo's state.**",
            "Never touch another branch's uncommitted work",
            "**Start with branch, dirty-tree, remote PR, and relevant workflow checks**",
            "**Detect active branches/PRs or local work touching the same repo/ paths**",
            OWN_WORKTREE_RULE,
            "**Never overwrite or clean another session's work** — no `git reset --hard`, `git clean`, or "
            "force-checkout over a branch you did not create this turn, even if it looks stale or abandoned.",
            "**Use a worktree when isolation is required and supported; otherwise pause and narrow scope, or escalate**",
            "**Re-check live state before pushes, PR operations, workflow dispatches, merges, promotions, or admin changes**",
            "**If remote state changed during work, reconcile and report the race",
            "removes only the **exact** item list a human approved",
            "Uncommitted work is never removed",
            "never force-retried",
            "Repository agents must not run ad-hoc cleanup of another session's state",
            "never `GITHUB_TOKEN` or a personal PAT",
            "must never reach `main`",
            "`core.autocrlf` normalizes",
            "heredoc does NOT strip leading whitespace",
            "`MSYS_NO_PATHCONV=1`",
            "No agent expands its own scope",
            "Read-only agents remain read-only",
            "it cannot grant permission, user approval, elevated scope",
            "explicit human confirmation naming the action, repo, target, and material options in the current turn",
            "Always confirm before: a promote/release dispatch, a `/clean-workspace --apply`/`--prune` run, "
            "repo/secret creation, any non-`GET` admin API call, a ruleset/team/security-setting change, or a "
            "force-overwrite of generated workspace drift (`sync-workspace.sh --force`).",
            "No direct push to a protected trunk (`dev`/`main`/`master`) from any session, org or repo tier. "
            "There is no standing exception.",
            "is a ceiling, not a suggestion",
            "must not fork the shared workflow",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, text)

    def test_moved_procedures_stand_in_full_where_the_short_text_points(self) -> None:
        workspace_doc = WORKSPACE_CLAUDE.read_text(encoding="utf-8")
        for path in ("../.claude/commands/dispatch.md", "../../.claude/commands/dispatch.md"):
            self.assertIn(f"`{path}`", workspace_doc)
        dispatch = (REPO_ROOT / "workspace/.claude/commands/dispatch.md").read_text(encoding="utf-8")
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        for heading in ("## Handoff packet (org → repo)", "## Handback packet (repo → org)", "## Agent result envelope"):
            self.assertIn(heading, dispatch)
        self.assertIn('"Auto-versioning (`bump-type`)" and "Promotion reconciliation"', workspace_doc)
        self.assertIn("### Auto-versioning (`bump-type`)", readme)
        self.assertIn("### Promotion reconciliation", readme)
        for name, doc, parts in (("dispatch.md", dispatch, DISPATCH_TEXT), ("README.md", readme, VERSIONING_TEXT)):
            text = " ".join(doc.split())
            for part in parts:
                with self.subTest(file=name, part=part[:60]):
                    self.assertIn(part, text)

    def test_short_handback_names_every_field_of_the_full_one(self) -> None:
        # Repo sessions do not load dispatch.md; they see only the short form.
        text = " ".join(WORKSPACE_CLAUDE.read_text(encoding="utf-8").split())
        short = text[text.index("A repo session working from a brief returns:"):text.index("### Agent result envelope")]
        for field in ("repo, branch, PR, commits, files changed", "tests/QA/runtime verification",
                      "review/security disposition", "deviations from the brief", "integration conflicts",
                      "open risks", "follow-up work", "promote/release/admin action still required"):
            with self.subTest(field=field):
                self.assertIn(field, short)

    def test_design_contract_names_the_current_token_file(self) -> None:
        # Consumers compare their vendored copy with these values.
        content = (REPO_ROOT / "design/tokens.shared.css").read_bytes().replace(b"\r\n", b"\n")
        contract = (REPO_ROOT / "governance/design-system.md").read_text(encoding="utf-8")
        self.assertIn(hashlib.sha256(content).hexdigest(), contract)
        blob = hashlib.sha1(b"blob %d\0" % len(content) + content, usedforsecurity=False).hexdigest()
        self.assertIn(blob, contract)

    # 8. Permission-limited GitHub query ---------------------------------------------
    def test_permission_limited_is_a_first_class_verification_state(self) -> None:
        self.assertIn("permission-limited", VALIDATOR.VERIFICATION_STATES)
        validator_src = VALIDATOR_PATH.read_text(encoding="utf-8")
        # Auth/scope failures in every live-check function must WARN, never ERROR.
        self.assertIn('report.warn("live-security"', validator_src)
        self.assertIn('report.warn("live-teams"', validator_src)
        self.assertNotIn('report.error("live-security"', validator_src)
        self.assertNotIn('report.error("live-teams"', validator_src)


def _findings(report: Any) -> list[str]:
    return [line for line in report.render().splitlines() if re.search(r"\b(WARN|ERROR)\b", line)]


class LiveCheckTests(unittest.TestCase):
    """The --live checks against a faked GitHub API: no call leaves the machine."""

    def run_check(self, func: Any, *args: Any, api: dict[str, Any]) -> str:
        """Run one live check. `api` maps a path to its data, or to a (data, status, error) tuple;
        a path that is not listed answers 404."""
        def fake(path: str) -> tuple[Any, int | None, str | None]:
            answer = api.get(path, (None, 404, "HTTP 404: Not Found"))
            return answer if isinstance(answer, tuple) else (answer, 200, None)

        report = VALIDATOR.Report()
        with mock.patch.object(VALIDATOR, "gh_api", side_effect=fake):
            func(*args, report)
        self.assertFalse(report.has_errors, report.render())
        return "\n".join(_findings(report))

    FORBIDDEN = (None, 403, "HTTP 403: Forbidden")
    OFFLINE = (None, None, "timed out")

    # Teams ---------------------------------------------------------------------
    def test_active_team_that_exists_is_no_finding(self) -> None:
        out = self.run_check(VALIDATOR.check_live_teams, {"team-a": "active"}, api={"orgs/AutomationNexus/teams/team-a": {"slug": "team-a"}})
        self.assertEqual(out, "")

    def test_team_state_that_disagrees_with_github_is_reported(self) -> None:
        out = self.run_check(VALIDATOR.check_live_teams, {"gone": "active", "new": "desired"}, api={"orgs/AutomationNexus/teams/new": {"slug": "new"}})
        self.assertIn("gone: registry state is 'active', but the team does not exist", out)
        self.assertIn("new: exists live", out)

    def test_team_that_cannot_be_asked_is_not_checked(self) -> None:
        out = self.run_check(VALIDATOR.check_live_teams, {"team-a": "active"}, api={"orgs/AutomationNexus/teams/team-a": self.OFFLINE})
        self.assertIn("team-a: not checked", out)

    # Branch protection ---------------------------------------------------------
    REPO = {"app": {"default_branch": "dev"}}
    PUBLIC = {
        "visibility": "public",
        "security_and_analysis": {k: {"status": "enabled"} for k in ("secret_scanning", "secret_scanning_push_protection", "dependabot_security_updates")},
    }

    def protection(self, dev: Any, main: Any) -> str:
        base = "repos/AutomationNexus/app"
        api = {base: self.PUBLIC, f"{base}/rulesets": [], f"{base}/branches/dev": dev, f"{base}/branches/main": main}
        return self.run_check(VALIDATOR.check_live_security_and_rulesets, self.REPO, api=api)

    def test_classic_branch_protection_counts_without_rulesets(self) -> None:
        self.assertEqual(self.protection({"protected": True}, {"protected": True}), "")

    def test_unprotected_branch_is_named(self) -> None:
        out = self.protection({"protected": True}, {"protected": False})
        self.assertIn("'main'", out)
        self.assertNotIn("'dev'", out)

    def test_protection_that_cannot_be_asked_is_not_checked(self) -> None:
        self.assertIn("not checked", self.protection({"protected": True}, self.FORBIDDEN))

    def test_hidden_security_settings_are_not_checked(self) -> None:
        base = "repos/AutomationNexus/app"
        out = self.run_check(
            VALIDATOR.check_live_security_and_rulesets, self.REPO,
            api={base: {"visibility": "public"}, f"{base}/rulesets": [{"name": "protect-dev"}]},
        )
        self.assertIn("security settings not checked", out)
        self.assertNotIn("not enabled", out)

    # CODEOWNERS ----------------------------------------------------------------
    def codeowners(self, errors: Any, teams: Any) -> str:
        text = "* @AutomationNexus/team-a\n/.github/ @AutomationNexus/team-b\n"
        base = "repos/AutomationNexus/app"
        api = {
            f"{base}/contents/.github/CODEOWNERS?ref=dev": {"content": base64.b64encode(text.encode()).decode()},
            f"{base}/codeowners/errors?ref=dev": errors,
            f"{base}/teams?per_page=100": teams,
        }
        return self.run_check(VALIDATOR.check_live_codeowners, self.REPO, {"team-a", "team-b"}, api=api)

    WRITERS = [{"slug": "team-a", "permission": "push"}, {"slug": "team-b", "permission": "maintain"}]

    def test_codeowners_errors_are_reported_with_their_line(self) -> None:
        out = self.codeowners({"errors": [{"line": 2, "kind": "Unknown owner"}]}, self.WRITERS)
        self.assertIn("line 2: Unknown owner", out)

    def test_team_without_write_cannot_be_an_owner(self) -> None:
        out = self.codeowners({"errors": []}, [{"slug": "team-a", "permission": "triage"}])
        self.assertIn("team-a (triage)", out)
        self.assertIn("team-b (no access)", out)

    def test_codeowners_that_cannot_be_asked_are_not_checked(self) -> None:
        out = self.codeowners(self.FORBIDDEN, self.OFFLINE)
        self.assertIn("CODEOWNERS errors not checked", out)
        self.assertIn("owner teams not checked", out)

    # Org repo list ---------------------------------------------------------------
    LIST = "orgs/AutomationNexus/repos?per_page=100&page={}"

    def test_unregistered_repo_is_reported_from_every_page(self) -> None:
        first = [{"name": "app"}] * 99 + [{"name": "old", "archived": True}]
        out = self.run_check(
            VALIDATOR.check_live_unregistered_repos, self.REPO,
            api={self.LIST.format(1): first, self.LIST.format(2): [{"name": "stranger"}]},
        )
        self.assertIn("stranger", out)
        self.assertNotIn("old", out)

    def test_repo_list_that_cannot_be_asked_is_not_checked(self) -> None:
        out = self.run_check(VALIDATOR.check_live_unregistered_repos, self.REPO, api={self.LIST.format(1): self.FORBIDDEN})
        self.assertIn("not checked", out)


class DeskDenylistTests(unittest.TestCase):
    """The root and the desks carry the shared deny baseline, each Bash deny with its twin."""

    def check(self, change: Any = None) -> Any:
        baseline = json.loads((REPO_ROOT / "templates/_shared/.claude/settings.json.template").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            for rel in (".claude", "domains/apps/.claude"):
                data = json.loads(json.dumps(baseline))
                if change and rel.startswith("domains"):
                    change(data["permissions"]["deny"])
                target = Path(tmp) / rel / "settings.json"
                target.parent.mkdir(parents=True)
                target.write_text(json.dumps(data), encoding="utf-8")
            report = VALIDATOR.Report()
            VALIDATOR.check_workspace_denylists(["apps"], report, workspace_dir=Path(tmp))
            return report

    def test_committed_desk_settings_pass(self) -> None:
        report = VALIDATOR.Report()
        VALIDATOR.check_workspace_denylists(["platform", "cognitivesystems", "apps"], report)
        self.assertEqual(_findings(report), [])

    def test_complete_settings_pass(self) -> None:
        self.assertFalse(self.check().has_errors)

    def test_missing_baseline_deny_is_an_error(self) -> None:
        report = self.check(lambda deny: deny.remove("Read(**/master.key)"))
        self.assertTrue(report.has_errors)
        self.assertIn("Read(**/master.key)", report.render())

    def test_bash_deny_without_powershell_twin_is_an_error(self) -> None:
        report = self.check(lambda deny: deny.append("Bash(extra-tool:*)"))
        self.assertTrue(report.has_errors)
        self.assertIn("PowerShell(extra-tool:*)", report.render())

    def test_missing_settings_file_is_an_error(self) -> None:
        report = VALIDATOR.Report()
        with tempfile.TemporaryDirectory() as tmp:
            VALIDATOR.check_workspace_denylists(["apps"], report, workspace_dir=Path(tmp))
        self.assertTrue(report.has_errors)


if __name__ == "__main__":
    unittest.main()
