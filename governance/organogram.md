# Organogram

Rendered view of `registry.yml`. If this file and the registry ever disagree,
the registry wins — re-run `python scripts/validate-governance.py` and
regenerate this file's tables by hand until a generator exists.

## Human governance (outside the AI rank chain)

These are the only entities holding real GitHub permissions.

| Team | Default repo permission | Purpose | State |
|---|---|---|---|
| `automationnexus-admins` | admin | Org ownership, billing, ruleset/security-setting changes, final escalation | active |
| `automationnexus-platform` | maintain | Owns the platform domain — `.github` (reusable workflows, scripts, rulesets, this registry) and the 5 `template-*` repos | active |
| `automationnexus-security` | triage | Security-sensitive paths org-wide — workflows, permissions, secrets hygiene, denylists | active |
| `automationnexus-release` | write | Promote/release paths — dispatch triggers, release workflows, tag/version policy | active |
| `automationnexus-cognitivesystems` | write | Owns the cognitivesystems domain — the live-infrastructure digital twins (`Proxmox_Systems`, `MikroTik_Systems`, `HomeAssistant`) | active |
| `automationnexus-apps` | write | Owns the apps domain — `StackHull`, `Uploadarr`, `Memberarr` and `MediaRefinery` | active |

The four functional teams (admins, platform, security, release) were created and
verified live 2026-07-14 (`gh api orgs/AutomationNexus/teams`) — see "Resolved"
item #10 below. The domain teams replaced `automationnexus-app-maintainers`
in the 2026-12 domain re-organisation ("Resolved" item #13) and were verified live
2026-12-19. The `stackhull` domain merged into `apps` on 2026-12-20 ("Resolved"
item #15): `automationnexus-apps` owns `StackHull` too, and the
`automationnexus-stackhull` team is retired from the registry (removed on GitHub
the same day). The retired `app-maintainers` team is gone from the registry but
still exists on GitHub until an admin removes it (a human-confirmed admin change).

## Domains

Every repository belongs to exactly one of three domains, and each domain has one
owning team (`domains:` in `registry.yml`; the validator enforces the
exactly-one rule and that each repo's `owning_team` equals its domain's).

| Domain | Owning team | Repos | Desk (canonical source) |
|---|---|---|---|
| `platform` | `automationnexus-platform` | `.github`, `template-python-docker`, `template-python-pypi`, `template-docker-ha-addon`, `template-infra-main-only`, `template-ha-config` | `workspace/domains/platform/` |
| `cognitivesystems` | `automationnexus-cognitivesystems` | `Proxmox_Systems`, `MikroTik_Systems`, `HomeAssistant` | `workspace/domains/cognitivesystems/` |
| `apps` | `automationnexus-apps` | `StackHull`, `Uploadarr`, `Memberarr`, `MediaRefinery` | `workspace/domains/apps/` |

"CognitiveSystems" is the infrastructure brand and the id of the
`cognitivesystems` domain; it is no longer a repo name (the product repo is
`StackHull`). Domain desk content is not part of this registry change — it ships
as a separate PR under `workspace/domains/`, and until then the validator warns
that the desk directories do not exist yet.

Work runs at one of three tiers, and **a session opens at the lowest folder
containing all the repos it will touch**: the **org desk** (workspace root: the
org agents and cross-domain work), a **domain desk** (`<root>/<domain>/`:
coordination across repos inside one domain), or a **repo** session (that repo's
own team). `CLAUDE.md` cascades up through every folder; `.claude/` does not, so
each tier loads only its own agents.

### External dependencies

Third-party repositories the org builds on, outside its own control
(`external_dependencies:` in `registry.yml`):

| Id | Repo | Visibility | Consumed by | What it is |
|---|---|---|---|---|
| `arcrunner-image` | `ghostkernel-core/ARCRunner` | public | `platform`, `cognitivesystems` | Builds the runner image that both ARC runner pools use. Maintained in a personal account, not the org. |

## AI rank chain

Every node below is a Claude Code role, not a GitHub identity — see
`README.md`'s "Humans vs. AI" section. `escalation_target` always terminates
at a human operator.

```
                                human operator
                                      |
                    -----------------------------------
                    |                                  |
             chief-architect                    security-officer
           (org-lead, read-only)             (org-lead, read-only)
                    |
              ------------------
              |                |
        release-manager   org-inspector
       (org-lead,         (org-operational,
        cross-repo-write,  read-only)
        confirmation-
        required)

Domain desk agents (`desk_agents:` in the registry; load only in a session opened
at `<root>/<domain>/`, never at the org desk — the platform desk carries the
`.github`-internals roles):
  platform/          platform-engineer (repo-write), template-steward (repo-write)
  cognitivesystems/  infra-lead (read-only), infra-inspector (read-only)
  apps/              apps-lead (read-only), pack-integrator (read-only)

Every full/config-only repo (independently, not a child of any org agent):
 .github meta-repo team: architect, workflow-engineer, reviewer,
   security-auditor, qa-gatekeeper (full roster present)
 architect -> {domain engineers} -> reviewer -> security-auditor -> qa-gatekeeper
 (repo-core team, read-only except domain engineers which are repo-write)
```

`release-manager` escalates to `chief-architect`, and `org-inspector` also
escalates to `chief-architect`. `chief-architect` and `security-officer`
escalate directly to the human operator — no AI node is their parent.

`platform-engineer` and `template-steward` are **platform-desk** agents
(`domains:` → `platform` → `desk_agents`): a session opened at `platform/`
loads them alongside the org `CLAUDE.md`. They keep their escalation targets
(`template-steward` → `platform-engineer` → `chief-architect`). The desk's
commands — `/sync-templates`, `/sync-workspace`, `/clean-workspace` — are
registered as `desk_commands` and load only in that session; a root session
routes that work to the platform desk instead of running it itself.

Repo-core teams are **not** children of any org agent in the runtime sense —
org agents cannot spawn repo-tier agents (subagents cannot spawn subagents,
and `.claude/` doesn't cascade). The link is a **handoff brief**, produced by
`/dispatch`, not a spawn. See `../workspace/CLAUDE.md` → "Handoff protocol".

## Repository × team-policy × sync-role matrix

| Repo | Domain | Class | Default branch | Team policy | Sync role | Owning team | State |
|---|---|---|---|---|---|---|---|
| `.github` | platform | meta | `master` | meta-core | canonical-source | automationnexus-platform | active |
| `template-python-docker` | platform | template (A) | `main` | full-core | template-target | automationnexus-platform | active |
| `template-python-pypi` | platform | template (B) | `main` | full-core | template-target | automationnexus-platform | active |
| `template-docker-ha-addon` | platform | template (C) | `main` | full-core | template-target | automationnexus-platform | active |
| `template-infra-main-only` | platform | template (D) | `main` | stub | template-target | automationnexus-platform | active |
| `template-ha-config` | platform | template (E) | `main` | full-core | template-target | automationnexus-platform | active |
| `Proxmox_Systems` | cognitivesystems | config-only | `dev` | full-core | consumer | automationnexus-cognitivesystems | needs-verification |
| `MikroTik_Systems` | cognitivesystems | config-only | `dev` | full-core | consumer | automationnexus-cognitivesystems | active |
| `HomeAssistant` | cognitivesystems | config-only | `dev` | full-core | consumer | automationnexus-cognitivesystems | active |
| `StackHull` | apps | full | `dev` | full-core | consumer | automationnexus-apps | active |
| `Uploadarr` | apps | full | `dev` | full-core | consumer | automationnexus-apps | active |
| `Memberarr` | apps | full | `dev` | full-core | consumer | automationnexus-apps | active |
| `MediaRefinery` | apps | full | `dev` | full-core | consumer | automationnexus-apps | active |

Every row above is active and confirmed live except `Proxmox_Systems`
(`needs-verification`: created 2026-12-19; still to verify are its first promote,
which seeds `VERSION` and cuts the first tag, and its deny list against the shared
baseline). All four `apps` repos, `StackHull` included, are on the `dev`/`main`
flow since 2026-12-21 (see resolved item 16); no main-only exception remains.

## Repo-core team (every `full-core`/`meta-core` repo)

| Role | Model | Decision rights | Mutation class |
|---|---|---|---|
| `architect` | sonnet (high effort) | Proposes boundaries/sequencing/validation needs; does not implement | read-only |
| `qa-gatekeeper` | haiku | Final release/PR evidence gate; pass/fail, not preference | read-only |
| `reviewer` | sonnet | Independent challenge function; no rewrites unless explicitly assigned | read-only |
| `security-auditor` | sonnet (high effort) | Independent challenge function; no rewrites unless explicitly assigned | read-only |

Repo-local additions (`domain_agents`, `extra_qa_gates`, `extra_orchestration`
in `registry.yml`) are registered orchestration profiles, not defects: e.g.
HomeAssistant's `yaml-engineer`/`live-inspector`/`drift-sync`/`release-operator`
+ `dry-run-deploy` (the last of these names the `/deploy-dry-run` command, not
an agent file -- `extra_orchestration` entries are not required to resolve to
a `.claude/agents/*.md` file the way `domain_agents`/`extra_qa_gates` are).
`scripts/validate-governance.py` now checks every full-core/meta-core repo's
`domain_agents` + `extra_qa_gates` against what's actually on disk in that
repo's sibling clone (see "Resolved" #7 below).

## Task routing (org desk and platform desk)

| Task type | Route to | Command |
|---|---|---|
| Current org state / "is something broken?" | `org-inspector` | `/org-status` |
| Delivery-board snapshot (Status/Repository/at-risk/in-flight counts) | `org-inspector` | `/board-status` |
| Cross-repo design / multi-repo planning | `chief-architect` | `/dispatch` |
| Work spanning several repos inside one domain | domain desk (open Claude at `<domain>/`) | direct session |
| `.github` platform work (workflows, templates, rulesets, scripts) | platform desk (`platform-engineer`) | open Claude at `<root>/platform/` (from the root: `/dispatch`) |
| Release / promote | `release-manager` | `/promote` (human-confirmed) |
| Org-wide security review | `security-officer` | `/org-audit` |
| Template ↔ app-repo shared-layer drift | platform desk (`template-steward`) | open Claude at `<root>/platform/`, then `/sync-templates` (human-confirmed) |
| Workspace root refresh | platform desk (`platform-engineer`) | open Claude at `<root>/platform/`, then `/sync-workspace` (human-confirmed) |
| Workspace leftover cleanup | platform desk (`platform-engineer`) | open Claude at `<root>/platform/`, then `/clean-workspace` (human-confirmed) |
| New repo | `chief-architect` | `/new-repo` (human-confirmed) |

## Open items

### Resolved

1. **`.github` meta-repo team** — `architect` and `security-auditor` are
   present in `.claude/agents/` alongside `workflow-engineer`, `reviewer`,
   `qa-gatekeeper`. Full roster confirmed live 2026-07-14.
2. **StackHull (then named CognitiveSystems)** — `CLAUDE.md` routed to a nonexistent `/pr` command.
   Fixed: pipeline text repointed at the real `/prepush` command, and the
   ambiguous "first four agents" wording replaced with "four core roles".
   Landed as PR #56 in that repo.
3. **ModelDeck routing table** — the `architect` agent existed locally but
   was missing from the visible subagent/routing table in
   `ModelDeck/CLAUDE.md`. Fixed: added to the routing table and the
   Subagents table. Landed as ModelDeck PR #107.
4. **ModelDeck default branch** — re-checked live 2026-07-14: `main`, which
   matches `ModelDeck/CLAUDE.md`'s own documented rationale (HA add-on store
   and `schedule:` triggers both read the default branch). Not drift —
   recorded as a registered exception in `registry.yml` rather than something to
   change. (ModelDeck was retired 2026-11-30; its registry entry was removed.)
5. **ModelDeck `.claude/settings.json`** — re-checked live 2026-07-14:
   already carries both `Bash(git push origin dev:*)` and
   `Bash(git push origin main:*)` denies. Already fixed by the time this was
   re-verified — no further action needed.
6. **Template group D (`template-infra-main-only`)** — re-checked live
   2026-07-14: `.claude/commands/` (`execute`, `prepush`, `qa`) and
   `.claude/agents/` (`qa-gatekeeper`) match the canonical
   `templates/D-infra-main-only/` bundle exactly. No drift, no policy
   decision needed.
7. **Stale `opus/sonnet/opus`-style model-tier prose** — swept every prose
   location that names a model/effort tier for an agent role (`docs/ai-
   migration.md`, root and template `CLAUDE.md`/`README.md` files, this
   file, `workspace/CLAUDE.md`) against each agent's own frontmatter and
   `registry.yml`. No stale or mismatched text found anywhere in the
   *canonical* sources — `opus` only ever appears as a documented
   main-session escalation directive (`/model opus`/`opusplan`), never as a
   per-agent tier claim. (A related but distinct instance of stale prose
   *was* later found in 4 live, unsynced template repos — see item #8; it's
   a sync-drift symptom, not a separate canonical-prose defect.)
8. **Full 12-repo conformance audit** — every repo's local clone inspected
   against `registry.yml`: core roster, domain agents, command references,
   routing-table completeness, read-only-role tool grants, and
   `settings.json` branch-protection denies. Full record:
   [`conformance.md`](conformance.md). Result: 7 of 12 repos conformant or
   a confirmed exception (`.github`, StackHull (then CognitiveSystems), MediaRefinery,
   ModelDeck, Uploadarr, HomeAssistant); the 5 template repos
   were found out of sync with a canonical change (commit `39558a0`,
   2026-07-11) that added the full shared core to groups A/B/C/E and a new
   `execute.md` to group D. `registry.yml` and `workspace/CLAUDE.md`
   (`pyproject.toml`/`bump-type` phrasing) updated accordingly, 2026-07-14.
9. **`scripts/sync-workspace.sh --force` and `scripts/sync-templates.sh`
   (all 5 groups), human-confirmed 2026-07-14.** Workspace root refreshed
   (backup at `workspace/.backups/20260714T161034Z/`). Template sync pushed
   real fixes to groups A/B/C/E (commits `abcc436`/`26d8524`/`513853a`/
   `441b80c`) — `team_policy` promoted `stub` → `full-core` for those four,
   their prior "starter repo, full team unjustified" exception blocks
   removed since 39558a0 made the full core their standard rendered state.
   Group D reported **already in sync** — its live `main` had actually been
   correctly synced since 2026-07-11 (commit `d225ea2`, ~4 min after
   `39558a0` landed). This means item #8's audit finding for group D, and
   this file's own prior "CORRECTED" note about it, were both wrong: the
   audit checked this repo's *local* clone in the workspace, which was 1
   commit behind `origin/main` because nothing had fetched it — a direct
   instance of the "never trust a stale local view" warning in
   `workspace/CLAUDE.md`'s concurrent-agent protocol. Re-verified by
   fetching `origin/main` directly before trusting either claim. All 5
   local template-repo clones fast-forwarded to `origin/main` as part of
   this fix. `registry.yml`'s group D note now documents this correction
   chain instead of repeating the error.
10. **Human GitHub team creation, org-team-based CODEOWNERS rollout, and live
    ruleset/security-setting changes (plan Sections 5/6/7), human-confirmed
    2026-07-14.** All 5 org teams created (`automationnexus-admins`,
    `automationnexus-platform`, `automationnexus-security`,
    `automationnexus-release`, `automationnexus-app-maintainers` — the last since
    replaced by the domain teams, see #13) with
    per-repo permissions assigned per this file's matrix; org-team-based
    `CODEOWNERS` rolled out to every repo (superseding the individual
    `@t-abraham` fallback StackHull (then CognitiveSystems)/HomeAssistant carried, and
    MediaRefinery's inert commented-out file). Live ruleset/security changes
    applied across the org — surfaced and closed one genuine gap in the
    process: `.github` itself had zero live branch-protection ruleset and no
    `protect-master.json`, because its own reusable `ci.yml`/`semgrep.yml`
    are `workflow_call`-only definitions it never triggered on its own PRs
    (confirmed live: `.github` PR #24 originally reported an empty
    `statusCheckRollup`). Fixed by adding thin `self-ci.yml`/`self-semgrep.yml`
    caller wrappers (following the reusable main-only workflow pattern and
    the semgrep caller of the repo then named `CognitiveSystems`) plus a `.yamllint`
    config (`extends: relaxed`, `line-length.max: 240` — same precedent)
    to accommodate this repo's own pre-existing long lines, then applying
    `protect-master.json` (`.github` PR #25). Applying the new ruleset
    retroactively blocked `.github` PR #24 (its head branch predated
    `self-ci.yml`, so the newly-required checks structurally couldn't report)
    — resolved by merging `master` into the PR branch so the checks would
    run, not by bypassing the ruleset. `.github` PR #24 then merged, landing
    this governance package on `master`.
11. **Shared-core drift propagation (`sync-shared-claude.sh`),
    human-confirmed 2026-07-14.** `.github` PR #24 had edited 3 canonical
    shared-core files (`agents/security-auditor.md`, `commands/execute.md`,
    `commands/release.md`) without propagating them downstream.
    `sync-shared-claude.sh` run against all 5 app repos (StackHull (then CognitiveSystems),
    MediaRefinery, ModelDeck, Uploadarr, HomeAssistant) opened one PR per repo,
    each
    touching exactly those 3 files and preserving every repo's own
    `description:` line and repo-specific content below the
    `<!-- repo-specific -->` marker. All 5 merged into `dev` via
    `auto-merge.yml`; re-diffed canonical vs. each repo's `origin/dev`
    afterward — all 8 shared files (the 3 just propagated plus the 5 already
    in sync) report identical.
12. **CODEOWNERS `main`-branch consistency (all 5 app repos),
    human-confirmed 2026-07-14.** Item #10 above landed org-team CODEOWNERS
    on every repo's `dev` branch; `main` had independently drifted per repo
    (StackHull (then CognitiveSystems)/HomeAssistant: stale `* @t-abraham`; MediaRefinery:
    commented-out placeholder; Uploadarr/ModelDeck: missing entirely). The
    originally planned fix — a CODEOWNERS-only PR branched straight from
    `origin/main` — turned out structurally impossible: `ci.yml`'s
    `guard-main-source` job rejects any PR into `main` whose head isn't
    `dev` or the `sync/publish-main-*` promote-artifact glob, for every repo
    running `branch-model: main-dev`. Renaming a branch to fake-match the
    glob was considered and rejected as masquerading as a promote artifact.
    Fix: dispatched real `promote-dev-to-main.yml` runs (`bump-type: patch`)
    for all 5 repos instead, carrying the already-correct `dev` CODEOWNERS to
    `main` through the org's actual sanctioned promote mechanism
    (HomeAssistant's caller declares no `bump-type` input at all, unlike the
    other 4 — dispatched with no flags, which the reusable workflow's own
    default silently no-ops there for a repo with no `pyproject.toml`).
    Version bumps landed as an accepted side effect (StackHull 0.0.9,
    MediaRefinery 0.0.5, Uploadarr 0.0.8, ModelDeck 0.0.11) with releases
    published. `git show origin/main:.github/CODEOWNERS` confirmed identical
    to each repo's `origin/dev` copy afterward. CODEOWNERS rollout is now
    fully closed on both `dev` and `main` for every repo.

13. **Four-domain re-organisation, 2026-12-19.** `registry.yml` gained
    `domains:` (platform, cognitivesystems, stackhull, apps), a `domain` field on
    every repository and a top-level `external_dependencies:`; `schema.json` and
    `scripts/validate-governance.py` were extended to match (every repo in exactly
    one domain, domain teams declared, a domain's team equal to its repos' teams).
    `automationnexus-app-maintainers` was replaced by three domain teams (live team
    and per-repo grants verified 2026-12-19; CODEOWNERS in HomeAssistant,
    MikroTik_Systems, MediaRefinery and Uploadarr already name the domain teams).
    The product repo is now `StackHull` (public, main-only — exception
    `stackhull-main-only`, and the public-repo hosted-runner exception was extended
    to it); `Proxmox_Systems` was registered; `LSIOCatalog` and `ProfilarrDatabase`
    were deleted upstream and the Profilarr mirror-sync exception removed; the ARC
    runner image's source repo is recorded as an external dependency; and
    stale "CognitiveSystems as a repo name" text was replaced across the workspace
    layer and governance docs. Template files and the repo-root `CLAUDE.md` were
    not touched by that sweep (see "Still open").
14. **Platform-desk roles moved off the org desk, 2026-12-20.** The
    `.github`-internals agents `platform-engineer` and `template-steward`, and the
    commands `/sync-templates`, `/sync-workspace` and `/clean-workspace`, are now
    **platform-desk** entries (`domains:` → `platform` → `desk_agents` /
    `desk_commands` in `registry.yml`; canonical files under
    `workspace/domains/platform/.claude/`). They no longer render into the
    workspace root's `.claude/`; a session opened at `platform/` loads them.
    `schema.json` and `scripts/validate-governance.py` validate desk agents and
    commands (a desk command's owner must be a desk agent on the same desk; desk
    agents and commands may not shadow org ones or repeat across desks).
15. **`stackhull` domain merged into `apps`, 2026-12-20.** After the repo deletions the
    `stackhull` domain held one repo (`StackHull`). It is dissolved: `StackHull` is in
    the `apps` domain under `automationnexus-apps`, its desk agent `pack-integrator`
    moved to the apps desk (`workspace/domains/apps/.claude/agents/`), and the
    `automationnexus-stackhull` team is retired in the registry (deleted on GitHub the
    same day). `StackHull` kept the `stackhull-main-only` exception at the time
    (retired 2026-12-21, item 16) and its topic is now `domain-apps`. Three domains
    remain: `platform`, `cognitivesystems`, `apps`.
16. **`StackHull` moved to the `dev`/`main` flow, 2026-12-21.** `StackHull` is now in
    parity with the other app repos: a `dev` branch exists and is the default branch,
    `promote-dev-to-main.yml@v1` is its promote path (pyproject bump, strip-dev-only;
    `.github/dev-only-paths` keeps the AI/dev files off `main`), `auto-merge.yml@v1`
    is called at the floating tag, and CI, CodeQL, dependency-review, docs and
    keep-prs-current run on `dev` and `main`. Releases are unchanged: promote merges
    `dev` into `main`, then a human-pushed `vX.Y.Z` tag triggers the repo-local
    `release.yml` (PyPI via OIDC). Repo settings allow merge commits; classic branch
    protection is applied on `dev` and `main` with the seven CI checks required
    (strict) and no linear-history requirement. The `stackhull-main-only` exception
    is retired from `registry.yml`. PRs from `dev` are merged by CI-Bot except those
    touching `.github/` inside `StackHull`, which the repo merges by hand.

### Still open

Nothing remains open for the 2026-07 rollout above. From the 2026-12 domain
re-organisation:

- **Domain desks.** Shipped under `workspace/domains/<id>/` (desk `CLAUDE.md` +
  `.claude/`, rendered to `<root>/<id>/` by `scripts/sync-workspace.sh` when the
  folder exists) and registered in `registry.yml` (`domains:` → `desk_agents:` /
  `desk_commands:`).
- **Workspace refresh.** `workspace/` changed, so `scripts/sync-workspace.sh`
  must refresh the workspace-root copy (human-confirmed); the validator reports the
  drift until then.
- **Retire `automationnexus-app-maintainers` on GitHub** (admin, human-confirmed).
- **Memberarr CODEOWNERS** still names `automationnexus-platform`; it should name
  `automationnexus-apps` like the other apps (Memberarr PR).
- **StackHull**: on the `dev`/`main` flow since 2026-12-21 (item 16); branch protection
  is classic protection on `dev` and `main` (no ruleset, public repo) and there is no
  CODEOWNERS file. Its `.claude/` team was committed to `main` while the repo was
  main-only (StackHull PR #192, 2026-12-20); it is dev-only from now on, so the first
  promote strips it from `main`. `sync-shared-claude.sh` now targets it with PR base
  `dev`. Still to do: its workflows use the bare `ubuntu-latest` label (convention is
  `ubuntu-24.04`); its vendored `tokens.shared.css` differs from the canonical file in
  the header comment only.
- **Proxmox_Systems** needs its first promote and a deny-list check before `active`.
  `scripts/sync-shared-claude.sh` now targets it (default `TARGETS` list and
  `repo_prefix` `px`); the first run is a separate human-confirmed step, and shared
  files without the `<!-- repo-specific -->` marker are skipped with a warning until
  migrated by hand.
- **Template bundle text** — `templates/B-python-pypi/CLAUDE.md` and `README.md` now
  name `StackHull` instead of the old repo name `CognitiveSystems`; the `template-python-pypi`
  repo gets the fix only after a human-confirmed `scripts/sync-templates.sh` run.
- **`ci-health.yml`** hard-codes a short repo list (`MediaRefinery`, `StackHull`,
  `Uploadarr`, `HomeAssistant`; StackHull added 2026-12-21); Memberarr and the twins
  are not swept. Since 2026-12-21 it tells ARC from GitHub-hosted by the job's runner
  group (`default` = ARC, `GitHub Actions` = hosted), because the jobs API does not add
  an implicit `self-hosted` label to ARC jobs; it gates the caller `release.yml` as
  well as the shared release workflows, skips jobs that never got a runner, and reports
  jobs from runs created before their fix (Uploadarr's pack job, fixed in #368) as
  history instead of failing.
