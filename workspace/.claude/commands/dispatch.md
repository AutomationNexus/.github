---
description: Route a task through the org — target repos, ordering, per-repo handoff briefs.
argument-hint: <task description>
---

Follow the org-root operating protocol below to dispatch `chief-architect` and route this task:
$ARGUMENTS

This file is the full text of that protocol, of both packets and of the agent result envelope.
The rules that hold without this command are in `CLAUDE.md`, "Org-root operating protocol",
"Agent result envelope" and "Unified authority and confirmation".

## The seven steps

1. **Classify and route.** Identify the request type and route it:
   status → `org-inspector` (`/org-status`); delivery-board snapshot → `org-inspector`
   (`/board-status`); cross-repo design → `chief-architect` (`/dispatch`); release/promote
   → `release-manager` (`/promote`); security → `security-officer` (`/org-audit`); new repo
   → `chief-architect` (`/new-repo`). **Platform-desk work** — `.github` internals
   (`platform-engineer`), workspace refresh (`/sync-workspace`) and leftover cleanup
   (`/clean-workspace`) — is not an org-tier job: emit a handoff to a session opened at
   `platform/`, where those agents and commands load.
2. **Refresh state.** Before planning or acting, capture local branch/dirty state and live
   PR/workflow/ruleset state for every affected repo — see "Concurrent-agent protocol" and the
   "Emergency / doubt checklist" in `CLAUDE.md`. A `cancelled` run is ambiguous until you check
   for a resulting PR/tag; don't assume it did nothing.
3. **Build the dependency graph.** Shared-workflow/canonical `.github` changes land first;
   consumers follow; workspace/template propagation (`sync-workspace.sh`/`sync-shared-claude.sh`)
   only happens after the canonical change merges.
4. **Delegate bounded work.** Every org-agent assignment names scope, inputs, allowed actions,
   output format, dependencies, and completion criteria. No agent expands its own scope or
   performs an outward-facing action that was delegated only as research — see "Unified authority
   and confirmation" in `CLAUDE.md`.
5. **Produce repo handoffs.** Repo-tier agents are location-bound and cannot be spawned from the
   root — emit a handoff brief per affected repo instead (below).
6. **Collect handbacks.** Require each repo session to return the handback packet (below) before
   treating that repo's slice as done.
7. **Close out from live evidence.** Re-check PR/check/release state before declaring the
   cross-repo task complete; record unresolved blockers and `permission-limited` checks
   explicitly rather than omitting them.

Relay the briefs to the user with the instruction to open a Claude Code session in each
target repo — repo-tier agents only load there. For small mechanical cross-repo edits the root
session may edit files and open PRs directly instead of producing a full handoff, but then
follows each repo's `CLAUDE.md` and runs its QA gate commands manually (its QA agents aren't
loaded here).

## Handoff packet (org → repo)

Every handoff brief includes:

- repository and execution order relative to other repos in this task;
- goal, non-goals, starting/target branch;
- likely paths and relevant `CLAUDE.md` constraints;
- required repo agents/commands and risk track (see "Repo-tier standard" in `CLAUDE.md`);
- shared-workflow/template dependencies this repo's change relies on;
- file ownership and forbidden overlap (when more than one repo/agent touches related paths);
- permission/secret constraints;
- review, security, QA, runtime, and rollback requirements;
- expected PR target, release/version impact, and escalation triggers;
- the required handback fields (below) — restated so the repo session knows what it must return.

## Handback packet (repo → org)

Every repo session working from a handoff brief returns:

- repo, branch, PR, commits, files changed;
- tests/QA/runtime verification, with pass/fail evidence — not just "ran QA";
- review/security disposition;
- deviations from the brief and any integration conflicts found;
- open risks, follow-up work, and any promote/release/admin action still required.

The org root reconciles handbacks against the dependency graph from step 3 before marking the
cross-repo task complete.

## Agent result envelope

The two packets are the report contract for an entire repo session's work against a brief. One
level down, every **individual agent assignment** — org tier or repo tier, dispatched via the
Agent tool or by name, in a single session or across many — returns this envelope instead of
free-form prose:

- assignment ID (a short label the invoking session can match request→result by) and the parent
  task it serves;
- scope completed **and** scope not attempted — state the latter explicitly; "didn't get to X" is
  a result, not a caveat to bury in a footnote;
- findings or changes, with file:line or file/path evidence — no unsupported claims;
- assumptions made and any contracts affected (API/schema/workflow/shared file);
- validation run and validation explicitly omitted, and why;
- blockers, risks, a confidence level, and the recommended next recipient (main session, a
  specific peer agent, or human);
- state-changing actions actually performed — normally **none** for research/review agents
  (`architect`, `reviewer`, `security-auditor`, `qa-gatekeeper`, `org-inspector`,
  `security-officer`, `chief-architect`). A non-empty list here from an agent whose
  `mutation_class`/`confirmation_class` in `governance/registry.yml` is `read-only` is itself a
  defect to report up, not something to silently accept.

The orchestrating session (main session, or the repo session assembling a handback) integrates
these envelopes. Agents do not exchange them directly with each other outside of what the
orchestrating session relays — a peer agent's envelope is evidence for the orchestrator's
decision, never a standing authorization for another agent's next action.
