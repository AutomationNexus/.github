# New-repo starter bundles

`scripts/bootstrap-repo.sh <owner/repo> <group> <public|private>` scaffolds a new
empty repo from these bundles: `scripts/compose-template.sh` copies the
`templates/_shared/` base layer plus the `templates/<group>/` overlay into the repo
and pushes that as the first commit on `main`, then bootstrap wires secrets,
branches and protection. Replace the `REPLACE_ME*` placeholders, then add the
required secrets.

Each bundle ships its wrappers on the org's self-hosted ARC labels, which is what a
private repo uses. A **public** repo runs on GitHub-hosted runners instead — see
"Runners: private repos on ARC, public repos on GitHub-hosted" below.

| Group | Use for | Branch model | Release | Runners (private repos) |
|-------|---------|--------------|---------|---------|
| **A — python-docker** | Python service shipping a Docker image | main-dev | `release-docker` | `["linux","x64","k3s","ubuntu-latest"]` |
| **B — python-pypi** | Python package published to PyPI | main-dev | `release-pypi` | `["linux","x64","k3s","ubuntu-latest"]` |
| **C — docker-ha-addon** | Docker app + in-repo HA add-on folder(s) (proven pattern: a Docker app shipping its own HA add-on) | main-dev | `release-docker` + in-repo add-on pin sync (no separate add-on release) | `["linux","x64","k3s","ubuntu-latest"]` |
| **D — infra-main-only** | Image/infra builder, single branch | main-only | custom build | `["linux","x64","k3s","ubuntu-latest"]` |
| **E — ha-config** | Home Assistant config repo | main-dev | `release-tag` (tag + GitHub Release from `VERSION`) | `["linux","x64","k3s","ubuntu-latest"]` |

## Secrets every repo needs
- `CI_BOT_APP_ID`, `CI_BOT_APP_PRIVATE_KEY` — the AutomationNexus CI Bot GitHub App (install the App on the repo first).

## Extra secrets by group
- **B (PyPI):** `PYPI_API_TOKEN` (project- or account-scoped). Add as a repo secret.
- Docker/GHCR push uses the built-in `GITHUB_TOKEN` — no extra secret.

## Private repos (GitHub Free, no rulesets)
Groups A, B, C and E ship `auto-revert: true` in `ci.yml` and rely on the CI guards. Public repos instead get
rulesets (`protect-dev`/`protect-main`) with the CI-Bot App as bypass actor — see
`../rulesets/`.

## Which bundles raise a version
Groups A, B, C and E pass `bump-type` to the promote: A, B and C raise the version in
`pyproject.toml`, E in `VERSION`. In group C a promote that an add-on change starts by itself
passes `none`, so it makes no release. Group D has no promote.

## Runners: private repos on ARC, public repos on GitHub-hosted
The org rule is visibility-based (governance exception `public-repo-ci-github-hosted` in
`governance/registry.yml`):

- **Private repo** — self-hosted ARC only: every `runner-labels` (and `publish-runner`)
  input stays `'["linux","x64","k3s","ubuntu-latest"]'`, as shipped in the bundles.
- **Public repo** — GitHub-hosted for every workflow, promote and release included: every
  `runner-labels` (and `publish-runner`) input must be `'["ubuntu-24.04"]'`. The org's
  ARC runner group refuses public repositories (`allows_public_repositories=false`), so a
  wrapper left on the ARC labels queues with no runner at all. Never use bare
  `ubuntu-latest` for this: it is not hosted-only. A direct `runs-on:` job (group C's
  `sync-addon-stable`, group D's example `build-image.yml`) takes
  `runs-on: ["ubuntu-24.04"]` or `runs-on: ubuntu-24.04` instead.

`scripts/bootstrap-repo.sh <owner/repo> <group> public` does the public rewrite for you
before `dev` is created (every wrapper file, the `pull_request_target` trigger that GitHub
blocks in public repos is taken out of `auto-merge.yml`, plus `auto-revert: false` — the
auto-revert job mints a CI-Bot token and stays on ARC, so public repos rely on the
rulesets instead). For a repo that already exists, make the same edit by PR.

## AI tooling (Claude Code)
- Full-team groups A/B/C/E ship the org-standard shared core from
  `_shared/.claude/`: `architect` (sonnet/high), `qa-gatekeeper` (haiku), `reviewer`
  (sonnet), `security-auditor` (sonnet/high), plus `/execute`, `/qa`, `/prepush`,
  `/release`. The group-specific `.claude/` directory overlays that core (e.g. C's
  add-on QA, E's yamllint/HA QA) and wins on conflicts.
- Group D deliberately uses a minimal team: only `qa-gatekeeper` +
  `/execute`/`/qa`/`/prepush`; shared core copy is skipped.
- Every group gets `.claude/settings.json` from
  `_shared/.claude/settings.json.template` when the bundle is composed. A/B/C/D
  correctly have no bundle-level settings copy; E legitimately overlays it with
  `secrets.yaml` denies. This is composition, not a missing file.
- Each group ships a real, ready-to-use `CLAUDE.md`; no bootstrap step needed — just
  open the repo in Claude Code.
- Convention: `CLAUDE.md`/`.claude/` are committed on `dev`, stripped from `main` by
  `.github/dev-only-paths` (group D / main-only repos are a documented exception — see
  that group's `CLAUDE.md`). Only `CLAUDE.local.md` and `.claude/settings.local.json` are
  gitignored (personal, never shared).
- No model/provider/router config in any template — Claude Code talks directly to
  Anthropic with the operator's own account.

## How a new repo gets its files (there are no live template repos)

This directory is the **one canonical source** of the starter bundles. The five
live `template-*` repos that used to mirror it were removed on 2026-12-21 (they
were manual direct-push copies, had Actions disabled so nothing checked them, and
drifted badly once). `tests/test_templates.py` checks these bundles on every
`.github` PR instead, so a change here is tested before any repo uses it.

Create an **empty** repo and let bootstrap compose the bundle into it:

```bash
gh repo create AutomationNexus/<new-repo> --private
scripts/bootstrap-repo.sh AutomationNexus/<new-repo> <A|B|C|D|E> private
```

`scripts/compose-template.sh <group> <dir>` is the composition step on its own
(`_shared` base layer + group overlay, group wins on same-path conflicts). For a
repo that already exists, compose into a scratch dir and commit the files by PR.
