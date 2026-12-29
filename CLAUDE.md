# CLAUDE.md — automationnexus/.github

This is the AutomationNexus org meta-repo: reusable GitHub Actions workflows, repo
templates (groups A–E), branch-protection rulesets, the bootstrap/sync scripts
that wire a new repo together, and the org's AI/human governance registry
(`governance/`). See `README.md` for the full architecture; this file
is instructions for Claude Code when working in this repo specifically.

The canonical source of truth for org agents, commands, human teams, repo
ownership, and documented exceptions is
[`governance/registry.yml`](governance/registry.yml) — see
[`governance/README.md`](governance/README.md) for terminology and the
human-vs-AI distinction, and [`governance/organogram.md`](governance/organogram.md)
for a rendered hierarchy and repo/team/task matrix.

## What this repo is NOT

It is not an application. There is no build, no tests to run for "the product" —
the "product" is the workflow YAML and the template bundles. Validate changes by
reasoning about the YAML/script logic and, where possible, by checking out a
consumer repo and running its CI.

## Golden rule: reusable workflows, never copy-paste

- `.github/workflows/*.yml` here are called by every consumer repo via
  `uses: automationnexus/.github/.github/workflows/<name>.yml@v1`.
- If a consumer repo needs new behavior, the fix is a new **generic input** on the
  shared workflow — never a one-off fork in the consumer repo. Precedent: `build-args`,
  `main-source-allow-glob`, `exclude-paths`, `strip-dev-only-paths`, `bump-type`,
  `main-only` (auto-merge.yml).
- Tag stable changes to `@v1` only after they're proven.

## Templates (`templates/<group>/` + `templates/_shared/`)

- Five groups: `A-python-docker`, `B-python-pypi`, `C-docker-ha-addon`,
  `D-infra-main-only`, `E-ha-config`. Each is a full starter bundle.
- `templates/_shared/` holds files common to multiple groups (gitignore, dev-only-paths,
  githooks, CLAUDE.md template, tools). Groups compose from `_shared` plus their own
  group-specific files, via `scripts/compose-template.sh <group> <dir>`.
- **There are no live `template-*` repos.** The five live template repos were removed on
  2026-12-21: the bundles here are the one canonical source, checked by
  `tests/test_templates.py` on every `.github` PR. A new repo gets its files from
  `scripts/bootstrap-repo.sh`, which composes the bundle into the empty repo.

## Bootstrap script (`scripts/bootstrap-repo.sh`)

Wires a new repo in one step: for an empty repo it first scaffolds the group bundle
from `templates/` (via `scripts/compose-template.sh`) as the first commit on `main`,
then creates `dev`, sets repo secrets (`CI_BOT_APP_ID`, `CI_BOT_APP_PRIVATE_KEY`,
`PYPI_API_TOKEN` for group B), applies rulesets for public repos. Treat this script carefully — it writes real repo secrets
via `gh secret set`. Never hardcode a token value in this repo; it only ever reads
from the operator's local env at bootstrap time.

## AI tooling convention (org-wide)

This org standardizes on Claude Code. The standard per-repo layout:

- `CLAUDE.md` at repo root — project-specific instructions.
- `.claude/agents/*.md` — repo-specific subagents.
- `.claude/settings.json` — permission denylist (secrets, destructive git ops); never
  put provider/model routing or tokens here.
- `.claude/settings.local.json` — personal, gitignored, never committed.
- `CLAUDE.local.md` — personal per-project notes, gitignored, never committed.

**Dev-only convention (this org's choice):** `CLAUDE.md` and `.claude/` are committed
on `dev` but must be stripped from `main`. The promote-dev-to-main workflow only does this
when its caller passes `strip-dev-only-paths: true` — every consumer repo's
`.github/workflows/promote-dev-to-main.yml` must set it (alongside a `.github/dev-only-paths`
file) or these files will reach `main` and fail `ci.yml`'s Guard Main Files hygiene check.
`main` stays a lean, AI-instructions-free public artifact. Full rationale and rollout status:
[`docs/ai-migration.md`](docs/ai-migration.md).

`templates/_shared/CLAUDE.md.template` and `templates/_shared/.claude/` are the seeds
new repos start from — keep them in sync with whatever pattern proves out during rollout.

## Meta-repo AI team

This repo runs the full repo-core roster (`architect`, `reviewer`,
`qa-gatekeeper`, `security-auditor`) plus one domain specialist
(`workflow-engineer`), same as any other full org repo — `.github` is
platform infrastructure with real implementation risk (reusable-workflow
contracts every consumer depends on), not a special case that skips review.

| Agent | Model | Role |
|-------|-------|------|
| `architect` | sonnet (high effort) | Plans reusable-workflow contract changes, template propagation, ruleset structure, cross-repo compatibility — before implementation |
| `workflow-engineer` | sonnet | Implements workflow/template/ruleset/sync-script changes |
| `reviewer` | sonnet | Independent review — compat regressions, unsafe token use, template drift, script hazards |
| `security-auditor` | sonnet (high effort) | Actions permissions, CI-Bot credential use, ruleset bypass scope, template secret hygiene, sync-script safety |
| `qa-gatekeeper` | haiku | Final local validation gate before PR |

Routing: multi-file or contract-shape changes start with `architect`;
`workflow-engineer` implements; `reviewer` (and `security-auditor` when a
change touches workflows/permissions/secrets/rulesets/sync scripts) checks
before `qa-gatekeeper` gates the PR. Full agent roster, decision rights, and
mutation classes are registered in [`governance/registry.yml`](governance/registry.yml)
under `repositories: .github` and `repo_core_team:`.

## Frontend design system (`design/` + `governance/design-system.md`)

The org's React SPAs share one substrate, and it is defined here, not in any consumer
repo: `design/tokens.shared.css` (primitive + semantic tokens, vendored by each app at
`src/styles/tokens.shared.css`) and `governance/design-system.md` (fixed stack, native-first
/ Radix-only-where-needed widget policy, the Playwright+axe gate, adoption status).
StackHull (formerly CognitiveSystems) is the reference implementation. Change the shared layer by PR to
`master` and have consumers re-vendor it — never patch a vendored copy in place, and never
add a second widget library or CSS framework to a consumer without amending the contract
first.

## Org-tier workspace layer (`workspace/`)

`workspace/` is the canonical, versioned source for the AutomationNexus workspace root's
`CLAUDE.md` + `.claude/` (the "CTO desk": 4 org agents + 6 org commands) and for the three
domain desks under `workspace/domains/<id>/` (each a `CLAUDE.md` + `.claude/` with desk
agents and commands; the platform desk carries `platform-engineer` and
`/sync-workspace`, `/clean-workspace`, which load only in a session opened at
`platform/`). The workspace
root is not a git repo, so `scripts/sync-workspace.sh` copies this layer into place locally;
`--check` reports drift and `--force` backs up before overwrite (or before deleting a **stale**
file: one under the managed `.claude/` subtrees that `workspace/` no longer ships). Edit
`workspace/` here via PR to `master`, never the root copies.

The workspace root may be flat (`<root>/<repo>`) or grouped by domain (`<root>/<domain>/<repo>`,
worktrees in `<root>/_worktrees/`, a `.an-workspace-root` marker file at the root); the three
scripts that look at it (`sync-workspace.sh`, `clean-workspace.sh`, `validate-governance.py`)
find the root by that marker (falling back to the clone's parent) and resolve a repo at either
path, so repos can move into their domain folder one at a time. The three domain folders
(`platform`, `cognitivesystems`, `apps`) and `_worktrees/` are expected structure,
never orphans. A domain folder (or `_worktrees/`) is never accepted as the root itself — not via a
stray marker inside `platform/`, an explicit `--root`, or a folder whose parent holds the marker —
in all three scripts. `clean-workspace.sh` never offers a leftover that holds git work at any depth
(a case-variant or typo'd domain folder, `apps/<group>/<clone>`, `_worktrees/<dir>/<worktree>`,
`backup/a/b/c/<clone>`, a bare repository such as `mirror.git`): it is reported as protected/keep, and apply
re-checks. The same rule guards every removal, by `--apply` and `--prune` alike: a merged worktree that
holds a nested clone, bare repository or another registered worktree (git ignores ignored content when
it judges a worktree clean, so `git worktree remove` would take it along), and a stray dir under
`.claude/worktrees/` with a repository anywhere inside, are protected. A symlink or NTFS junction is never
a leftover: an entry under `<repo>/.claude/worktrees/` that is a link (or a `.claude` / `.claude/worktrees` that is
one) is reported as `orphan-link`/keep with nothing behind it scanned, and `--apply` refuses a stray whose path
is a link or not a direct child of that folder, so a link can never get its target deleted. `--prune` looks at a
worktree again right before removing it (dirty now: kept; only pure line-ending noise is forced), and leaves one
holding ignored secrets (`.env`, keys) to `--apply`; a decisions file whose `scan_id` cannot be aged is refused.
`sync-workspace.sh` also refuses
`/`, a drive root and `$HOME` as the root, and refuses a root where a domain folder, a desk's
`CLAUDE.md`/`.claude`, or a parent of any managed file is a symlink or an NTFS junction. `workspace/domains/<d>/`
(a domain desk) renders to `<root>/<d>/` only when that folder already exists.

`scripts/clean-workspace.sh` reclaims the workspace root to its target end state — **repo
clones (in domain folders) + `_worktrees/` + `.claude/` + `CLAUDE.md`**, with pending work surviving as pushed branches inside
the clones. It works in stages so it never guesses intent: `--check`/`--scan` (default,
read-only) inventories clones, registered worktrees, parked checkouts, stray worktree
dirs, and orphan scratch/artifact directories and classifies each (merged / active /
pending / stale / orphan / keep-dirty); `--apply --decisions <file>` removes only the
exact IDs in a `scan_id`-stamped, human-approved decisions file, after re-scanning and
comparing per-item fingerprints (state moved → exit 4; refused/failed → exit 5, never
force-retried); `--verify` asserts the base holds only clones (flat or under a domain folder)
+ `_worktrees/` + `.claude` + `CLAUDE.md`.
Uncommitted work is never removed — it is reported and kept. A worktree that may be in use (a git
lock file, a `logs/HEAD` entry younger than 24 hours, or a state that cannot be read) is `active`
and kept; one that holds a link to a folder is `protected` and the link is named (`git worktree remove`
can empty the folder behind a junction; the script never removes the link itself). Both are looked at
again right before a removal, activity last. A worktree at another commit than at the scan is kept, and a
branch is deleted only while it still points at the commit of the scan. An approval cannot remove what the
scan keeps. An edit hidden by `skip-worktree` or `assume-unchanged` counts as uncommitted work. An item ID
that occurs twice, in the scan or in the decisions file, is refused (exit 3). The script never runs
`git worktree prune`: it would erase the git data of a worktree that was moved by hand. So a worktree whose
folder was deleted by hand stays registered and its branch stays. When the folder is really gone and was not
just moved, a person clears that entry with `git -C <clone> worktree remove <old path>`; for a moved worktree
on no branch that would drop the last pointer to its commits. A check that fails never counts as "nothing
found": the item is kept or refused. `--dry-run` works only with `--apply`. The names of
ignored secret files (never their contents) are the last field of an `@@ITEM` row, for the approval
table; `--prune` keeps such a worktree and names them. `--prune` is the legacy
merged-only path (tip is an ancestor of `origin/dev`/`main`/`master`, or `gh` reports a
MERGED PR for the branch). Apart from a session removing the worktree it made itself once its pull
request is merged (`git worktree remove`, never `--force`, and only after a look at ignored files and
nested repositories, see `workspace/CLAUDE.md`), `/clean-workspace` (platform-desk command)
is the only sanctioned path and runs one read-only consult per repo reading that repo's own `CLAUDE.md`/agents before the
human approves the exact removal list. Everything is local-only — it never pushes and
never touches a protected trunk.

Two separate propagation scripts serve different protection models:

- `scripts/compose-template.sh` — bundle → a directory (`_shared` base layer + group
  overlay). Used by `scripts/bootstrap-repo.sh` to scaffold a new empty repo; there is no
  live template repo to sync.
- `scripts/sync-shared-claude.sh` — `_shared/.claude` → app repos (and StackHull).
  Protected-branch-safe: opens feature-branch PRs to `dev` with a noreply commit identity;
  preserves repo-specific content. New repos
  get the shared core at scaffold time from `scripts/compose-template.sh`.

## Do not

- Do not add per-repo model/provider/router config anywhere in this org. Claude Code
  is used directly against Anthropic; there is no proxy/router in the standard workflow.
- Do not commit real values for `CI_BOT_APP_PRIVATE_KEY`, `PYPI_API_TOKEN`, or any
  `.env`-style secret in any template or script.
- Do not auto-approve or self-merge `.github` PRs from any agent or session. This
  meta-repo's `master` merges are human-gated: a person reviews, then merges;
  GitHub-native auto-merge stays off. See README → "This repo's own `master` merges".
