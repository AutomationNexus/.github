# CLAUDE.md — stackhull desk

This is the **stackhull** domain desk: the folder `<workspace-root>/stackhull/`. A session
opened here loads this file, the desk's `.claude/` team, and the org `CLAUDE.md` above it. A
session opened inside `StackHull/` loads this file too (`CLAUDE.md` cascades up; `.claude/` does
not), so the rules below also bind work done in the product repo.

> **This file is generated.** Canonical source: `automationnexus/.github`,
> `workspace/domains/stackhull/CLAUDE.md`. Edit there (PR to `master`), then run
> `scripts/sync-workspace.sh`. Hand-edits here are flagged as drift and overwritten (after a
> backup) on the next sync. `.github` is a **public** repo: this file holds generic rules,
> routing and contracts only, never hosts, addresses or other live-system facts.

## Scope

The repo in this domain is `domains:` → `stackhull` in `governance/registry.yml` (authoritative):

| Repo | Role |
|---|---|
| `StackHull` | The product: a **public**, **main-only** repo that installs and manages self-hosted apps, and defines the pack contract that app repos ship against. Owning team `automationnexus-stackhull`. |

StackHull was renamed from CognitiveSystems. "CognitiveSystems" now means only the
infrastructure brand and the `cognitivesystems` domain; it is never this repo's name.

## When to open a session here

Rule of thumb: open Claude at the **lowest folder that contains every repo you will touch**.

| You want to… | Open Claude in |
|---|---|
| Change StackHull (feature, fix, docs, release prep) | `StackHull/`: it loads the repo's own team |
| Check an app pack against the pack contract before a pack or schema release; plan a contract change that apps must follow | **here**, `stackhull/` (`pack-integrator`) |
| A change that needs both StackHull and an app repo, or host/network/DNS work | the workspace root, so the handoffs to the `apps/` and `cognitivesystems/` desks can be issued |
| Work that spans domains (a release across repos, an audit, governance, cleanup) | the workspace root (org desk) |

This desk coordinates; implementation stays with the StackHull repo team (its `architect`,
`reviewer`, `qa-gatekeeper`, `security-auditor`, `app-engineer`, `frontend-engineer`).

## Routing to the repo team

| Task | Goes to |
|---|---|
| Any code, docs, test or CI change in StackHull | A session opened in `StackHull/`, in a worktree for parallel branches |
| Pack contract review (an app's `stackhull-pack/` against `docs/app-packs.md`) | Desk agent `pack-integrator`, read-only; it returns findings and a handoff to the apps domain |
| A pack/schema change that apps must follow | `pack-integrator` produces the handoff to the `apps/` desk; the app repos' own sessions implement |
| Host, network or DNS change that StackHull's design needs | Handoff to the `cognitivesystems/` desk (see "Observe ownership split") |
| Releasing | Repo session prepares the `chore/release-*` PR; the **human** pushes the tag |

## Handoffs and handbacks

Same packets as the org tier; full field lists are in the org `CLAUDE.md` ("Handoff packet",
"Handback packet", "Agent result envelope"). A pack-contract handoff to the apps domain states: which
contract rule changed or was violated (with the `docs/app-packs.md` section), the StackHull version
that introduces it, whether it is backward compatible or needs a `min_manager` bump, the exact
pack files affected, the app-side facts that must change in the same PR, and the handback it
expects. A handoff is text returned to the invoking session; do not commit agent-to-agent status
reports or progress logs.

## Collision protocol (reminder)

Full protocol: org `CLAUDE.md`. StackHull is the busiest repo in the org (several parallel
release and feature branches, each normally in its own worktree), so:

1. `git status --short --branch`, `gh pr list` and `gh run list` first, and again right before any
   push, PR operation or dispatch.
2. Another branch, an open PR on the same paths, or a release branch in flight is active work.
3. Never `reset --hard`, `clean` or force-checkout over a branch you did not create this turn.
4. Isolate in a worktree (`<root>/_worktrees/<repo>-<purpose>`, or `../<repo>-<purpose>` in the flat
   layout) off `origin/main` (StackHull has no `dev`).
5. If remote state changed during the work, report the race rather than continuing from a stale plan.

## Domain contracts

### Main-only flow and releases

- StackHull has **no `dev` branch**. Feature branch → PR → `main`; `auto-merge.yml` (main-only mode,
  pinned by commit SHA rather than the floating `@v1`) merges when checks pass. Never push `main`
  directly. The `dev`→`main` promote machinery and `bump-type` do not apply to it (registry
  exception `stackhull-main-only`; check that entry for whether the `protect-main` ruleset is live).
- A release is a `chore/release-*` PR into `main`, then a **human-pushed `vX.Y.Z` tag**, which
  triggers the repo's own `release.yml` (it refuses a tag whose commit is not on `main`, checks the
  tag against the package version, and publishes to PyPI by OIDC trusted publishing; no secret is
  stored).
- Its CI runs on GitHub-hosted runners (public repo, exception `public-repo-ci-github-hosted`).
  Verify with `runner_name` in the job record, not with green checks.

### Stop points that need a human

An agent prepares, plans and verifies; it does **not** do any of these without a human confirming
the exact action in the current turn:

1. **Pushing a release tag or publishing to PyPI.**
2. **Any write on a production VM** that runs StackHull (installing, restarting, editing state,
   running `hull` against it). Production is read-only to agents.
3. **Cloudflare** changes (DNS, tunnels, access policy, tokens).
4. **Repo settings**: rulesets, branch protection, secrets and variables, Actions and Pages settings,
   teams, visibility.

### Naming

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

### Pack contract

The authoritative contract is StackHull's own `docs/app-packs.md`; read it, do not paraphrase it
into the apps. The rules a desk or an app session must hold to:

- **Layout.** `pack.yml` (id, name, version, description, optional `min_manager`, apps) and
  `apps/<id>/app.yml`, with optional `hooks.py`, `files/` and `icon.svg`. Each `app.yml` is the same
  manifest a bundled app uses and passes the same validation.
- **Release stamping.** The app repo's release stamps the pack's `version` fields from the release
  tag and attaches the archive; nobody hand-bumps them for a release. The committed pair stays
  self-consistent.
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
- **App-side facts change in the same PR.** Anything the pack describes about the app (start-up,
  entrypoint, port, user, environment, secrets, mounts, hook steps) is part of the pack contract: the
  app PR that changes it updates the pack in that same PR.
- A change to the contract itself (manifest schema, allowlists, hook interface, `min_manager`
  semantics) is backward compatible or carries a `min_manager` bump, and gets a handoff to the
  `apps/` desk **before** the StackHull release that ships it.

### Observe ownership split

StackHull owns the **observe software**: the agents, ingest, storage, UI and docs for observing
hosts and apps. The **cognitivesystems** domain owns the **host, network and DNS changes** the push
design needs (firewall forwards, routes, DNS records, certificates and trust on the live
systems). A StackHull PR never contains those changes and never asks an agent to make them; it
hands them off to the `cognitivesystems/` desk, which sequences them through the twin repos'
guarded-apply operators. Ports, addresses and hostnames for that work stay in the private twin docs.

### Private facts

Production hosts, addresses, recovery material and anything else live stay out of StackHull's public
repo, out of this file and out of `.github`. If a task needs them, the human provides them in the
session or points to the private twin docs; they are never committed.
