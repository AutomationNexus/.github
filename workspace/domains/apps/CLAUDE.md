# CLAUDE.md — apps desk

This is the **apps** domain desk: the folder `<workspace-root>/apps/`. A session opened here
loads this file, the desk's `.claude/` team, and the org `CLAUDE.md` above it. Repo sessions
opened in a repo below this folder load this file too (`CLAUDE.md` cascades up; `.claude/` does
not), so the contracts below also bind work done inside an app repo or in `StackHull`.

> **This file is generated.** Canonical source: `automationnexus/.github`,
> `workspace/domains/apps/CLAUDE.md`. Edit there (PR to `master`), then run
> `scripts/sync-workspace.sh`. Hand-edits here are flagged as drift and overwritten (after a
> backup) on the next sync. `.github` is a **public** repo: this file holds generic rules,
> routing and contracts only, never hosts, addresses, credentials or other live-system facts.

## Scope

The repos in this domain are `domains:` → `apps` in `governance/registry.yml` (authoritative;
this table is a convenience copy). Owning team `automationnexus-apps`.

| Repo | Visibility | Runners | Branch flow | Notes |
|---|---|---|---|---|
| `StackHull` | **public** | GitHub-hosted, pinned version | `dev`/`main` | The product: installs and manages self-hosted apps and defines the pack contract; design-system reference implementation |
| `Uploadarr` | private | ARC pools | `dev`/`main` | Ships as a StackHull pack; design-system adopter |
| `Memberarr` | private | ARC pools | `dev`/`main` | Ships as a StackHull pack; design-system adopter (registered palette override) |
| `MediaRefinery` | **public** | GitHub-hosted `ubuntu-24.04` | `dev`/`main` | Not a pack; registered design-system exception (`mediarefinery-tailwind`) |

All four repos keep their version in `pyproject.toml` and have a React frontend; the promote bumps
it in all but `StackHull`. `StackHull` is public and on the same `dev`/`main` flow (since
2026-12-21; it prepares its version on `dev` and releases through a human-pushed tag, see below), and was the `stackhull` domain until that domain merged into `apps`
(2026-12-20). `StackHull` was renamed from CognitiveSystems; "CognitiveSystems" now means only
the infrastructure brand and the `cognitivesystems` domain, never the product.

## When to open a session here

Rule of thumb: open Claude at the **lowest folder that contains every repo you will touch**.

| You want to… | Open Claude in |
|---|---|
| Change one app (feature, fix, release prep) | that repo's folder: it loads the repo's own team and QA gate |
| Change StackHull (feature, fix, docs, release prep) | `apps/StackHull/`: it loads the repo's own team (`architect`, `reviewer`, `qa-gatekeeper`, `security-auditor`, `app-engineer`, `frontend-engineer`) |
| Apply the same change to several apps (a shared CI adoption, a coverage-baseline bump, a design-token re-vendor, a pack-manifest change), or plan a pack-contract change that apps must follow | **here**, `apps/`: plan it once and emit one handoff per repo |
| Check an app pack against the pack contract before a pack or schema release | **here**, `apps/` (`pack-integrator`) |
| Host, network or DNS work StackHull's design needs | the workspace root, handed off to the `cognitivesystems/` desk |
| Work that spans domains (a promote across repos, an audit, governance, cleanup) | the workspace root (org desk) |

## Routing to the repo teams

Desk agents (this folder's `.claude/agents/`):

- **`apps-lead`** (sonnet, high effort, read-only): routing, the collision protocol and one
  handoff brief per app repo. It writes no files and runs nothing that changes state.
- **`pack-integrator`** (sonnet, high effort, read-only): checks an app's `stackhull-pack/` against
  StackHull's pack contract (`docs/app-packs.md`) and returns one handoff brief per affected app
  repo.

Each repo has its own team (`architect`, `qa-gatekeeper`, `reviewer`, `security-auditor` plus
its domain engineers, per its `CLAUDE.md` "Subagents" table). All implementation happens in a
repo session. Needs the desk cannot meet go up, never sideways:

- any code, docs, test or CI change in StackHull or an app → a session opened in that repo;
- a shared-workflow need (new CI behavior) → the platform desk, as a **generic input** on the
  shared workflow, never a fork or inline copy in a repo;
- a pack-contract question, or a pack review → `pack-integrator` (this desk);
- host, network or DNS work → the `cognitivesystems/` desk (via the org desk);
- promote/release dispatch → the org desk (`release-manager`), human-confirmed;
- a StackHull release: the repo session prepares the `chore/release-*` PR; the **human** pushes
  the tag.

## Handoffs and handbacks

Same packets as the org tier; read the full field lists before writing one: the workspace root's
`.claude/commands/dispatch.md` ("Handoff packet", "Handback packet", "Agent result envelope"),
one folder up from this desk. For an app repo a handoff also names the starting branch
(`origin/dev`), the repo's QA gate commands, the coverage baseline that must not drop, whether a
pack file or the design-token vendoring is affected, the version impact, and the PR target
(`dev`).

A pack-contract handoff to an app repo states: which contract rule changed or was violated (with
the `docs/app-packs.md` section), the StackHull version that introduces it, whether it is backward
compatible or needs a `min_manager` bump, the exact pack files affected, the app-side facts that
must change in the same PR, and the handback it expects. Handbacks return pass/fail evidence, not
"ran QA". A handoff is text returned to the invoking session; do not commit agent-to-agent status
reports or coordination files.

## Collision protocol (reminder)

Full protocol: org `CLAUDE.md`. Before any multi-repo or multi-agent action, and again right
before any push, PR operation, dispatch or merge:

1. `git status --short --branch`, `gh pr list` and `gh run list` for every repo touched.
2. Another session's branch, an open PR on the same files, or a running workflow is active work.
   App clones can be many commits behind `origin/dev`: fetch and re-branch from fresh `origin/dev`.
3. Never `reset --hard`, `clean` or force-checkout over a branch you did not create this turn.
4. Isolate in a worktree (`<root>/_worktrees/<repo>-<purpose>`, or `../<repo>-<purpose>` in the flat
   layout) off `origin/dev`.
5. Re-check live state right before every mutating call; if it moved, report the race.

## Domain contracts

### Branch flow and the shared CI contract (app repos)

- Feature branch → PR → `dev` → CI green → `auto-merge.yml` (CI-Bot, not GitHub's native
  auto-merge) → `dev` → human-dispatched `promote-dev-to-main.yml` (`bump-type`) → PR → `main` →
  `release.yml`. **Never push `dev` or `main`.** Never hand-edit a version in `pyproject.toml`
  (StackHull prepares it by pull request, see below).
- Every app calls the org's shared workflows `@v1` (CI, auto-merge, promote, release, docs,
  Semgrep); StackHull only auto-merge and promote (exception `stackhull-own-ci`). The wrappers stay thin; a new CI need is a generic input in `.github`, requested through
  the platform desk.
- `CLAUDE.md` and `.claude/` are committed on `dev` and stripped from `main`
  (`strip-dev-only-paths: true` plus the repo's `.github/dev-only-paths`).
- The shared-core agents and commands (`architect`, `qa-gatekeeper`, `reviewer`, `security-auditor`,
  `/execute`, `/qa`, `/prepush`, `/release`) come from `templates/_shared/.claude/` in `.github` via
  `scripts/sync-shared-claude.sh` PRs. A repo keeps its own `description:` and everything below the
  `<!-- repo-specific -->` marker.

### StackHull: dev/main flow and releases

- StackHull is on the same `dev`/`main` flow as the other repos (since 2026-12-21): feature branch →
  PR → `dev`, squash-merged by the shared `auto-merge.yml@v1` when checks pass (a PR that changes
  anything under `.github/` is merged by hand). Never push `dev` or `main` directly. `dev` reaches
  `main` only through `promote-dev-to-main.yml` (`strip-dev-only-paths: true`).
- A pull request prepares the release on `dev` (version in `pyproject.toml`, release notes,
  changelog), then the promote runs with **`bump-type: none`**. Never `patch`, `minor` or `major`:
  they count from the last tag and would overwrite a prepared minor or major version.
- A release is that promote plus a **human-pushed `vX.Y.Z` tag** on `main`, which triggers the
  repo's own `release.yml` (it refuses a tag whose commit is not on `main`, checks the tag against
  the package version, and publishes to PyPI by OIDC trusted publishing; no secret is stored).
  Unlike the other app repos the promote run does not cut the tag for StackHull.
- Its CI runs on GitHub-hosted runners (public repo, exception `public-repo-ci-github-hosted`).
  Verify with `runner_name` in the job record, not with green checks.
- Its `.claude/` team lives on `dev` like every other consumer: the promote
  strips it from `main`. `sync-shared-claude.sh` targets it with PR base `dev`.

### Stop points that need a human

An agent prepares, plans and verifies; it does **not** do any of these without a human confirming
the exact action in the current turn:

1. **Pushing a release tag or publishing to PyPI.**
2. **Any write on a production VM** that runs StackHull (installing, restarting, editing state,
   running `hull` against it). Production is read-only to agents.
3. **Cloudflare** changes (DNS, tunnels, access policy, tokens).
4. **Repo settings**: rulesets, branch protection, secrets and variables, Actions and Pages settings,
   teams, visibility.

### Naming (StackHull)

The product is **StackHull**; the package, import name and service are `stackhull`; the command-line
tool is `hull`. Never use `cs`, `CognitiveSystems` or `cognitivesystems` for the product, the repo,
the package, the CLI or any example. A stale `cs` in a doc, comment, test or example is a bug to fix.

### Public-content rule: no private app names

StackHull is public and its content (code, docs, tests, fixtures, examples, commit messages, PR
text, issues, release notes) must **never name a private app or repo**: in particular `uploadarr`
and `memberarr`, in any casing, and no detail that identifies them (private image registries,
hostnames, addresses, tracker or payment-provider names that give them away). Refer to "an app
pack" or "a private pack" generically. Fixtures use invented apps. Before a PR or release, the repo
session greps its diff for those names.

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
locally). StackHull is the reference implementation of the shared layer. Change it in `.github`
by PR and re-vendor; never patch a vendored copy or add a second widget library or CSS framework.
**MediaRefinery is the one app exempt from the shared tokens, the shared fonts and Radix** (exception
`mediarefinery-tailwind`: Tailwind and Headless UI), not from the accessibility gate: do not "fix" it
toward the shared tokens without a registry change first. Memberarr keeps the
shared tokens but has a registered palette override (exception `memberarr-premiere-palette`, colour and
typefaces only), and so do Uploadarr (exception `uploadarr-colour-themes`, nine user-selectable themes
and a heading typeface) and StackHull itself (exception `stackhull-colour-themes`, nine user-selectable
themes and its own interface typeface).

### Pack contract

The authoritative contract is StackHull's own `docs/app-packs.md`; read it, do not paraphrase it
into the apps. The rules a desk or an app session must hold to:

- **Layout.** `pack.yml` (id, name, version, description, optional `min_manager`, apps) and
  `apps/<id>/app.yml`, with optional `hooks.py`, `files/` and `icon.svg`. Each `app.yml` is the same
  manifest a bundled app uses and passes the same validation.
- **Release stamping.** The app repo's release stamps the pack's `version` fields from the release
  tag and attaches the archive; nobody hand-bumps them for a release. The committed pair stays
  self-consistent. Never edit the pack for a release.
- **Update ceiling.** A pack app's `update.ceiling` caps the tags StackHull applies on its own;
  StackHull refuses a pin above its ceiling. A **major** app release raises the ceiling to the new
  major; a host with the older pack treats that major as untested and does not apply it until the
  operator adds the new pack with `hull pack add --replace`.
- **`min_manager`.** The minimum StackHull version that may install the pack; raised only when the
  pack starts using a newer StackHull feature (for example a hook that older versions refuse to load).
- **Hooks run as root** on the operator's host and load only after the operator has seen and accepted
  the pack's exact content hash. Hooks stay minimal; any new hook step is reviewed as root-level code.
- **Privilege limits.** Pack apps cannot add capabilities, sysctls, the Docker socket or API, link
  networks or `config_root`; a pack that needs one belongs in the bundled catalog. They cannot use
  the reserved `custom` group, the `custom-` id prefix, or shadow a bundled, fixture or other pack's
  app id.
- **Same-PR rule.** Anything the pack describes about the app (start-up, entrypoint, port, user,
  environment, secrets, mounts, hook steps) is part of the pack contract: the app PR that changes it
  updates the pack in that same PR. Never change the pack alone unless it is a pack fix.
- A change to the contract itself (manifest schema, allowlists, hook interface, `min_manager`
  semantics) is backward compatible or carries a `min_manager` bump, and gets a handoff to the
  affected app repos **before** the StackHull release that ships it. `pack-integrator` produces
  that handoff.

App side (Uploadarr and Memberarr each ship a pack from `stackhull-pack/` in their own repo):

- The command is **`hull`**, never `cs`. There is no CI link from a (private) app to (public)
  StackHull; `hull pack add` validates the pack at install, so the app-side contract tests are the
  only early signal.
- A contract question that StackHull's docs do not answer goes to `pack-integrator` (this desk) as
  a handoff.

### Observe ownership split

StackHull owns the **observe software**: the agents, ingest, storage, UI and docs for observing
hosts and apps. The **cognitivesystems** domain owns the **host, network and DNS changes** the push
design needs (firewall forwards, routes, DNS records, certificates and trust on the live
systems). A StackHull PR never contains those changes and never asks an agent to make them; it
hands them off to the `cognitivesystems/` desk, which sequences them through the twin repos'
guarded-apply operators. Ports, addresses and hostnames for that work stay in the private twin docs.

### Public versus private runner rules

- **Public repos (StackHull, MediaRefinery):** every job, promote and release included, runs on
  GitHub-hosted runners with a **pinned version**, never `ubuntu-latest`: the ARC pools advertise
  that label too, so it does not pin the hosted pool. MediaRefinery pins `ubuntu-24.04`; StackHull
  pins its own version, and a leftover `ubuntu-latest` there is to be replaced, not copied. The ARC
  runner group refuses public repos, so a job there that asks for the ARC labels never starts.
- **Private repos (Uploadarr, Memberarr):** ARC pools only. A hosted label on a private repo is a
  finding (a bare `ubuntu-latest` silently lands on a hosted runner).
- **Verify with `runner_name`** in the job records of a real run
  (`gh api repos/AutomationNexus/<repo>/actions/runs/<id>/jobs --jq '.jobs[] | {name, runner_name}'`),
  not with green checks: a job can pass on the wrong runner.

### Runner capacity

The private repos of the whole org share 8 runners. An auto-merge run looks at the checks **once**
and ends; it never holds a runner while it waits, so open PRs cannot block each other. What is left
is plain capacity:

- Several PRs may be open at the same time. Many runs at once only wait longer in the queue; that
  is no reason to cancel them.
- A promote job in a private repo holds one runner for up to an hour while it waits for CI, so do
  not start many promotes together.
- Open PRs one after the other only where they change the same files, or where one needs the other
  merged first. StackHull's protected branches accept only an up-to-date branch, so every merge
  there makes its other open PRs run again.

## Where private facts live

Credentials, tracker and payment-provider details, host addresses and anything about a live
deployment stay in the private repos' own `docs/` and in operator secrets. They never enter this
desk, a public repo (StackHull or MediaRefinery), a PR body in a public repo, or an issue.
Production hosts, addresses, recovery material and anything else live stay out of StackHull's
public repo, out of this file and out of `.github`; if a task needs them, the human provides them
in the session or points to the private twin docs.
