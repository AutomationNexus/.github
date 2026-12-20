# CLAUDE.md — platform desk

This is the **platform** domain desk: the folder `<workspace-root>/platform/`. A session
opened here loads this file, the desk's `.claude/` team, and the org `CLAUDE.md` above it.
Repo sessions opened in a repo below this folder load this file too (`CLAUDE.md` cascades up;
`.claude/` does not), so everything here also binds work done inside a platform repo.

> **This file is generated.** Canonical source: `automationnexus/.github`,
> `workspace/domains/platform/CLAUDE.md`. Edit there (PR to `master`), then run
> `scripts/sync-workspace.sh`. Hand-edits here are flagged as drift and overwritten (after a
> backup) on the next sync. Public repo: this file holds generic rules, routing and contracts
> only, never hosts, addresses, key names or other live-system facts.

## Scope

The repos in this domain are `domains:` → `platform` in `governance/registry.yml` (that list is
authoritative; this one is a convenience copy):

| Repo | Role |
|---|---|
| `.github` | The meta-repo: reusable workflows, `templates/`, `scripts/`, `rulesets/`, `governance/`, `workspace/` (the canonical Claude layer for every desk). Trunk is `master`. |
| `template-python-docker`, `template-python-pypi`, `template-docker-ha-addon`, `template-infra-main-only`, `template-ha-config` | The five live starter repos, synced from `.github/templates/` by `scripts/sync-templates.sh`. Feature branch → PR → `main`; no `dev`. |

Owning team: `automationnexus-platform`. The platform domain serves every other domain, so a
platform change is a **contract change for all consumers**: treat it that way.

## When to open a session here

Rule of thumb: open Claude at the **lowest folder that contains every repo you will touch**.

| You want to… | Open Claude in |
|---|---|
| Change one platform repo (a workflow, a script, one template repo) | that repo (`.github/` or `template-*/`) |
| Design or land a change that spans `.github` and the template repos (a new shared-workflow input plus its template bundle plus the live template repos) | **here**, `platform/` |
| Add a generic input to a shared workflow because a consumer repo needs new CI behavior | **here** (the consumer repo hands the need up; see "Reusable workflows") |
| Work that spans domains (a release, an audit, governance, cleanup, a new repo) | the workspace root (org desk) |

The `.github` clone lives at `platform/.github` once the layout move has happened (until then it
sits flat at `<root>/.github`). The workspace scripts find the root through the
`.an-workspace-root` marker file, so they work from either location.

## Routing to the repo teams

Desk agents (this folder's `.claude/agents/`):

| Agent | Use for |
|---|---|
| `platform-engineer` | Implementing changes in `.github`: workflows, `templates/`, `scripts/`, `rulesets/`, `workspace/`. Edits files; PR flow only. |
| `template-steward` | Keeping `templates/` bundles, the five `template-*` repos and the app repos' shared Claude layer (`templates/_shared/.claude/`) consistent. |

Desk commands (this folder's `.claude/commands/`): `/sync-templates` (template repo sync,
human-confirmed, owner `template-steward`), `/sync-workspace` (workspace root / desk copy
refresh, human-confirmed) and `/clean-workspace` (workspace leftover cleanup: scan →
per-repo consult → exact-list confirmation → apply → verify, human-confirmed) — the last
two are owned by `platform-engineer`.

`.github` also has its own repo team (`architect`, `reviewer`, `qa-gatekeeper`,
`security-auditor`, `workflow-engineer`) that loads only in a session opened inside `.github`.
For a contract-shape change, plan with `architect`, implement with `platform-engineer` or
`workflow-engineer`, and gate with `reviewer`, `security-auditor` (workflows, permissions,
secrets, rulesets, sync scripts) and `qa-gatekeeper`.

## Handoffs and handbacks

The platform desk uses the same packets as the org tier; the full field lists are in the org
`CLAUDE.md` ("Handoff packet", "Handback packet", "Agent result envelope"). In short:

- **Handoff out** (to a consumer repo session): repo, order relative to the other repos, goal and
  non-goals, exact paths, the shared-workflow input it now relies on, QA gate, PR target, version
  impact, rollback, and the handback fields it must return.
- **Handback in**: repo, branch, PR, commits, files changed, pass/fail evidence, deviations, open
  risks and any promote/release/admin action still required.
- Order is always: shared-workflow change merged and (for `@v1` consumers) tagged **first**,
  consumers after, workspace/template propagation last.
- A handoff is text returned to the invoking session. Do not commit agent-to-agent status
  reports, progress logs or coordination files to any repo.

## Collision protocol (reminder)

The full protocol is in the org `CLAUDE.md`. Before any multi-repo or multi-agent action, and
again right before any push, PR operation, dispatch or merge:

1. `git status --short --branch`, `gh pr list` and `gh run list` for every repo touched.
2. Treat an open PR, another branch or a running workflow on the same paths as active work.
3. Never `reset --hard`, `clean` or force-checkout over a branch you did not create this turn.
4. Isolate in a worktree (`<root>/_worktrees/<repo>-<purpose>`, or `../<repo>-<purpose>` in the
   flat layout) off `origin/master` (`.github`) or `origin/main` (template repos).
5. Re-check live state immediately before every mutating call; if it moved, report the race.

## Platform contracts

### Reusable workflows

- Every consumer calls `automationnexus/.github/.github/workflows/<name>.yml@v1`. A consumer's new
  CI need becomes a **generic input** on the shared workflow, never a fork or an inline copy in
  the consumer. Precedent inputs: `build-args`, `main-source-allow-glob`, `exclude-paths`,
  `strip-dev-only-paths`, `bump-type`, `main-only`.
- Inputs stay **backward-compatible**: every consumer pins `@v1`, so a new input's default must
  reproduce the old behavior exactly. Tag `@v1` forward only after the change is proven. Only
  `v1` exists; do not create `v2`/`latest`.
- A contract change is checked against a consumer's wrapper (`.github/workflows/*.yml` in an app
  repo): validate YAML by reasoning through triggers, permissions and token logic, and `bash -n`
  scripts. Not every consumer is on the floating tag: StackHull pins `auto-merge.yml` by commit
  SHA, so a `v1` change reaches it only when its pin is bumped.

### CI-Bot App

Privileged operations (merges, promote-branch pushes, PR creation) mint a short-lived token with
`actions/create-github-app-token@v1` from the CI-Bot GitHub App, never `GITHUB_TOKEN` or a
personal token, so a bot push correctly cascades downstream workflow triggers. Never commit a
secret value: `scripts/bootstrap-repo.sh` reads secrets from the operator's local environment only.

### Templates and propagation

- Edit `templates/` and `workspace/` only by feature branch → PR → `master`. A merge to `master`
  is human-gated; no agent self-merges a `.github` PR.
- After editing anything under `templates/`, **flag that `scripts/sync-templates.sh` must be run
  separately**. It direct-pushes to the five template repos' `main`, the org's one documented
  direct-push exception, and needs explicit human confirmation every run. Run
  `scripts/sync-templates.sh --check` first. The template repos have GitHub Actions disabled on
  purpose; that is not a bug.
- After editing `templates/_shared/.claude/`, propagation to the app repos is
  `scripts/sync-shared-claude.sh` (feature-branch PRs to each repo's protected branch).
- After editing anything under `workspace/`, **flag that `scripts/sync-workspace.sh` refreshes the
  workspace-root copies** (root desk, and each domain desk folder that exists). It refuses to
  overwrite drift or delete stale files without `--force`, and backs up first. A file moved
  down into a desk (for example an agent or command now under `workspace/domains/<id>/.claude/`)
  is deleted from the root and its former parent by the next `--force` run, after the backup.
- `scripts/validate-governance.py` must report 0 errors before a governance or workspace PR.

### Rulesets and security settings

Private repos cannot carry rulesets on the org's Free plan; their safety net is the CI guards plus
`auto-revert`. Public repos may carry one. Applying or changing a ruleset, team, repo setting or
secret is an admin-state change: always confirm the exact action with the human first.

### External dependency: ARCRunner

The ARC runner pools build their jobs on an image produced by a repo **outside this org**:

- repo `ghostkernel-core/ARCRunner` (public, a personal account), image
  `ghcr.io/ghostkernel-core/arcrunner`;
- Node and the Playwright Chromium build are baked in, which is what removes the per-job setup
  cost measured in `docs/ci-performance.md`;
- it must stay **public** so the pools can pull it without credentials and GitHub-hosted runners
  can build it for free;
- it is registered under `external_dependencies:` in `governance/registry.yml` with its review
  triggers (made private, renamed, moved, deleted, a pool stops pulling it, the baked-in baseline
  stops being true, or it gains a credential).

It is not an org repo and is not part of the workspace: the platform desk watches it but does not
edit it. A change needed there goes to the human owner, who works in that repo directly.

## Where private facts live

Nothing about live hosts, runner infrastructure addresses or credentials belongs in this public
desk or in `.github`. The infrastructure details sit in the private twin repos' docs, for example
`Proxmox_Systems/docs/` (in the cognitivesystems domain), which a platform session can read when
it needs them.
