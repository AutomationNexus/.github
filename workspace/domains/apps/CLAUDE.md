# CLAUDE.md — apps desk

This is the **apps** domain desk: the folder `<workspace-root>/apps/`. A session opened here
loads this file, the desk's `.claude/` team, and the org `CLAUDE.md` above it. Repo sessions
opened in a repo below this folder load this file too (`CLAUDE.md` cascades up; `.claude/` does
not), so the contracts below also bind work done inside an app repo.

> **This file is generated.** Canonical source: `automationnexus/.github`,
> `workspace/domains/apps/CLAUDE.md`. Edit there (PR to `master`), then run
> `scripts/sync-workspace.sh`. Hand-edits here are flagged as drift and overwritten (after a
> backup) on the next sync. `.github` is a **public** repo: this file holds generic rules,
> routing and contracts only, never hosts, addresses, credentials or other live-system facts.

## Scope

The repos in this domain are `domains:` → `apps` in `governance/registry.yml` (authoritative;
this table is a convenience copy). Owning team `automationnexus-apps`. All three are
`dev`/`main`, pyproject-scoped (auto-versioned), with a React frontend:

| Repo | Visibility | Runners | Notes |
|---|---|---|---|
| `Uploadarr` | private | ARC pools | Ships as a StackHull pack; design-system adopter |
| `Memberarr` | private | ARC pools | Ships as a StackHull pack; design-system adopter (axe gate re-verification pending) |
| `MediaRefinery` | **public** | GitHub-hosted `ubuntu-24.04` | Not a pack; registered design-system exception (`mediarefinery-tailwind`) |

## When to open a session here

Rule of thumb: open Claude at the **lowest folder that contains every repo you will touch**.

| You want to… | Open Claude in |
|---|---|
| Change one app (feature, fix, release prep) | that repo's folder: it loads the repo's own team and QA gate |
| Apply the same change to several apps (a shared CI adoption, a coverage-baseline bump, a design-token re-vendor, a pack-manifest change) | **here**, `apps/`: plan it once and emit one handoff per repo |
| Work that touches an app and the pack contract in StackHull | the workspace root, so both the `apps/` and `stackhull/` desks can be briefed |
| Work that spans domains (a promote across repos, an audit, governance, cleanup) | the workspace root (org desk) |

## Routing to the repo teams

Desk agent (this folder's `.claude/agents/`): **`apps-lead`** (sonnet, high effort, read-only):
routing, the collision protocol and handoff briefs. It writes no files and runs nothing that
changes state.

Each app repo has its own team (`architect`, `qa-gatekeeper`, `reviewer`, `security-auditor`
plus its backend/frontend engineers, per its `CLAUDE.md` "Subagents" table). All implementation
happens in a repo session. Needs the desk cannot meet go up, never sideways:

- a shared-workflow need (new CI behavior) → the platform desk, as a **generic input** on the
  shared workflow, never a fork or inline copy in an app repo;
- a pack-contract question → the stackhull desk (`pack-integrator`);
- promote/release dispatch → the org desk (`release-manager`), human-confirmed.

## Handoffs and handbacks

Same packets as the org tier; full field lists are in the org `CLAUDE.md` ("Handoff packet",
"Handback packet", "Agent result envelope"). For an app repo a handoff names the starting branch
(`origin/dev`), the repo's QA gate commands, the coverage baseline that must not drop, whether a
pack file or the design-token vendoring is affected, the version impact, and the PR target
(`dev`). Handbacks return pass/fail evidence, not "ran QA". A handoff is text returned to the
invoking session; do not commit agent-to-agent status reports or coordination files.

## Collision protocol (reminder)

Full protocol: org `CLAUDE.md`. Before any multi-repo or multi-agent action, and again right
before any push, PR operation, dispatch or merge:

1. `git status --short --branch`, `gh pr list` and `gh run list` for every app touched.
2. Another session's branch, an open PR on the same files, or a running workflow is active work.
   App clones can be many commits behind `origin/dev`: fetch and re-branch from fresh `origin/dev`.
3. Never `reset --hard`, `clean` or force-checkout over a branch you did not create this turn.
4. Isolate in a worktree (`<root>/_worktrees/<repo>-<purpose>`, or `../<repo>-<purpose>` in the flat
   layout) off `origin/dev`.
5. Re-check live state right before every mutating call; if it moved, report the race.

## Domain contracts

### Branch flow and the shared CI contract

- Feature branch → PR → `dev` → CI green → `auto-merge.yml` (CI-Bot, not GitHub's native
  auto-merge) → `dev` → human-dispatched `promote-dev-to-main.yml` (`bump-type`) → PR → `main` →
  `release.yml`. **Never push `dev` or `main`.** Never hand-edit a version in `pyproject.toml`.
- Every app calls the org's shared workflows `@v1` (CI, auto-merge, promote, release, docs, nightly,
  Semgrep). The wrappers stay thin; a new CI need is a generic input in `.github`, requested through
  the platform desk.
- `CLAUDE.md` and `.claude/` are committed on `dev` and stripped from `main`
  (`strip-dev-only-paths: true` plus the repo's `.github/dev-only-paths`).
- The shared-core agents and commands (`architect`, `qa-gatekeeper`, `reviewer`, `security-auditor`,
  `/execute`, `/qa`, `/prepush`, `/release`) come from `templates/_shared/.claude/` in `.github` via
  `scripts/sync-shared-claude.sh` PRs. A repo keeps its own `description:` and everything below the
  `<!-- repo-specific -->` marker.

### QA gates and coverage baselines

- Each repo's `CLAUDE.md` "QA gates" section lists the exact commands (lint, type check, tests,
  frontend tests, build, the axe gate). `/qa` and `/prepush` run them through `qa-gatekeeper`; a PR
  is not ready until they pass locally.
- Each repo records its **coverage baseline** (backend threshold and frontend vitest thresholds) in its
  `CLAUDE.md` and config. A baseline is raised by a PR that shows the new number and is **never
  lowered** to make a change pass. A repo that does not yet record one is a finding to fix, not a
  reason to skip the gate.

### Design system

Every React SPA shares one substrate, defined in `.github`, not here: `governance/design-system.md`
(fixed stack, native-first and Radix-only-where-needed widget policy, the Playwright + axe gate at
zero violations on the WCAG 2.1 AA tags, both themes, three widths) and `design/tokens.shared.css`
(vendored **verbatim** at `src/styles/tokens.shared.css`, with only component-layer tokens kept
locally). Change it in `.github` by PR and re-vendor; never patch a vendored copy or add a second
widget library or CSS framework. **MediaRefinery is the one registered exception** (exception
`mediarefinery-tailwind`, a Tailwind frontend): do not "fix" it toward the shared tokens without a
registry change first.

### Pack contract, app side

Uploadarr and Memberarr each ship a StackHull app pack from `stackhull-pack/` in their own repo.
The authoritative rules are StackHull's `docs/app-packs.md`; the app-side obligations are:

- Edit the pack **only when the app changes what it needs from the host** (a new environment
  variable, secret, mount, capability or hook step), or to fix the pack. Never edit it for a
  release: the release stamps the pack's version fields from the tag and attaches the archive.
- A **major** release raises the pack's `update.ceiling` to the new major; operators then add the new
  pack (`hull pack add --replace`) before the app applies that major on its own.
- **Anything that changes start-up** (entrypoint, port, user, environment, secrets, mounts, hook
  steps) **changes the pack in the same PR**. The pack contract tests pin the mechanical parts; the
  rest is a review item.
- Pack hooks run as **root** on the operator's host: keep `hooks.py` minimal and review any new hook
  step as root-level code. `min_manager` rises only when the pack starts using a newer StackHull
  feature.
- The command is **`hull`**, never `cs`. There is no CI link from the (private) app to (public)
  StackHull; `hull pack add` validates the pack at install, so the app-side contract tests are the
  only early signal.
- A contract question that StackHull's docs do not answer goes to the stackhull desk as a handoff.

### Public versus private runner rules

- **Public repo (MediaRefinery):** CI jobs run on GitHub-hosted runners with the label
  **`ubuntu-24.04`**. Do not use a bare `ubuntu-latest`: the ARC pools advertise it too, so it does
  not pin the hosted pool. Only **secret-free** jobs go hosted. Anything that mints the CI-Bot token
  (`auto-revert`), and any release, promote, deploy or nightly job, stays on ARC.
- **Private repos (Uploadarr, Memberarr):** ARC pools only. A hosted label on a private repo is a
  finding (a bare `ubuntu-latest` silently lands on a hosted runner).
- **Verify with `runner_name`** in the job records of a real run
  (`gh api repos/AutomationNexus/<repo>/actions/runs/<id>/jobs --jq '.jobs[] | {name, runner_name}'`),
  not with green checks: a job can pass on the wrong runner.

### The ARC deadlock rule

The private ARC pool is small (the failure was learned on a pool of two runners). Each auto-merge
run **holds a runner while it waits** for its PR's checks, so two or more PRs open at the same time
can occupy every runner and starve all org CI, including the checks the waiters wait for. Therefore:

- **Open PRs one at a time** across the private repos. Do not fan a multi-repo change out as
  simultaneous PRs: open the next one when the previous has merged or its checks have finished.
- If CI is stalled with every runner busy on waiters, cancel or re-run the extra auto-merge waiters
  to free a runner (check first that a cancelled run has not already merged its PR), then continue.

## Where private facts live

Credentials, tracker and payment-provider details, host addresses and anything about a live
deployment stay in the private repos' own `docs/` and in operator secrets. They never enter this
desk, a public repo, a PR body in a public repo, or an issue.
