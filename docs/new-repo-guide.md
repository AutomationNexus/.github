# Creating a new AutomationNexus repo (groups A–E)

This guide gives you the fastest path to a new repo that already has the unified CI/CD,
branch protection, and secrets wired up.

## What CAN and CANNOT be auto-set

There are **no live template repos**: the five `template-*` GitHub repos were removed on
2026-12-21. The canonical starter bundles live in `templates/<group>/` of this repo and are
composed into a new, empty repo by `scripts/bootstrap-repo.sh` (via
`scripts/compose-template.sh`). So the model is: **create an empty repo; one bootstrap script
scaffolds the bundle and wires everything else.**

| Thing | Auto from bootstrap? | How it gets set |
|------|--------------------|-----------------|
| Workflow files, dev-only-paths, gitignore, `CLAUDE.md` + `.claude/` team | ✅ yes | `compose-template.sh` composes `templates/_shared/` + `templates/<group>/` into the empty repo's first commit on `main` |
| `dev` branch (besides `main`) | ✅ yes (all groups except D) | bootstrap creates `dev` from `main` |
| `CI_BOT_APP_ID`, `CI_BOT_APP_PRIVATE_KEY` | ❌ no | bootstrap sets repo secrets |
| `PYPI_API_TOKEN` (group B) | ❌ no | bootstrap sets repo secret |
| CI-Bot **App installation** on the repo | ✅ already (org-wide) | The App is installed on **All repositories** org-wide, so every new repo has it automatically |
| Rulesets (public) / guards (private) | ❌ no | bootstrap applies `rulesets/*.json` |
| Default branch = dev | ❌ no | bootstrap sets it |

> The **AutomationNexus CI Bot** App is installed org-wide ("All repositories"), so new repos get the
> App automatically. You still need the two **repo secrets** `CI_BOT_APP_ID` / `CI_BOT_APP_PRIVATE_KEY`
> per repo (org secrets can't target private repos on Free) — the bootstrap script sets them.

## Option 1 — empty repo + bootstrap (recommended)

The starter bundles are the canonical directories in `templates/<group>/` of this repo
(A–E). They are not repos; they are composed at scaffold time:

| Group | Bundle |
|------|--------|
| A python-docker | `templates/A-python-docker/` |
| B python-pypi | `templates/B-python-pypi/` |
| C docker-ha-addon | `templates/C-docker-ha-addon/` |
| D infra-main-only | `templates/D-infra-main-only/` |
| E ha-config | `templates/E-ha-config/` |

1. Create an **empty** repo in the org (`gh repo create AutomationNexus/<name> --private`, no
   README, no .gitignore, no license).
2. Run the bootstrap script (below) once: it composes the bundle into the first commit on
   `main`, then wires branches, secrets, default branch and protection.

> The scaffold is pushed to `main` first. The bootstrap then creates `dev` from `main` and sets
> it as the default for A/B/C/E except C (C's default stays `main` for the HA add-on repository
> feature). Group D stays main-only.
>
> The bundles are tested here, on every `.github` PR (`tests/test_templates.py`). Each
> shared-workflow call is checked against that workflow's declared inputs and secrets. The
> Python bundles (A/B/C) also get ruff, at the pinned version, and their smoke tests.
>
> To compose a bundle into an existing directory (e.g. to compare or to re-apply):
> `scripts/compose-template.sh <A|B|C|D|E> <target-dir>`.

### Claude Code team included by each bundle

Groups A/B/C/E compose the org-standard shared core from
`templates/_shared/.claude/` (`architect`, `qa-gatekeeper`, `reviewer`,
`security-auditor`; `/execute`, `/qa`, `/prepush`, `/release`) plus any group overlay
(C add-on QA, E HA/yamllint QA + secret denies). Add repo-specific domain engineers after
creation; do not rewrite the shared roles. Keep the `<!-- repo-specific -->` marker when
adding local instructions so future `scripts/sync-shared-claude.sh` updates preserve them.

Group D deliberately ships only `qa-gatekeeper` + `/execute`/`/qa`/`/prepush`, mirroring
group D's documented minimal-team policy. Every group's `.claude/settings.json` is seeded from
`templates/_shared/.claude/settings.json.template` at compose time; E overlays
additional `secrets.yaml` denies.

## Option 2 — the same, inline

```bash
gh repo create AutomationNexus/<new-repo> --private
CI_BOT_APP_ID=4168350 CI_BOT_APP_PRIVATE_KEY_PATH=/path/to/ci-bot.private-key.pem \
  scripts/bootstrap-repo.sh AutomationNexus/<new-repo> A private
```

`gh repo create --template` no longer applies: there is no template repo to copy from.

## Bootstrap script (scaffolds the bundle and wires everything else)

`scripts/bootstrap-repo.sh` in this repo does, for a given repo + group:

0. Check that the values it needs are set, before it changes anything.
1. Set repo secrets `CI_BOT_APP_ID`, `CI_BOT_APP_PRIVATE_KEY` (reads values from your local
   env), and for group B `PYPI_API_TOKEN`.
2. If the repo is still **empty** (no commits): compose `templates/_shared/` + the group
   overlay into it with `scripts/compose-template.sh` and push the first commit on `main`.
   A repo that already has commits is only wired (scaffold skipped).
3. Public repo: rewrite every workflow on the base branch to GitHub-hosted
   `["ubuntu-24.04"]`, switch `auto-revert` off (its job mints a CI-Bot token and stays on
   ARC) and take the `pull_request_target` trigger out of `auto-merge.yml` (GitHub blocks it
   in public repos; `workflow_run` does its work). Private repo: nothing — the ARC labels in
   the bundle are already right.
4. Create `dev` branch from `main` and set **default branch = dev** (skip for group D /
   main-only; group C keeps `main`). Then `allow_auto_merge=false`.
5. Public repo: apply `rulesets/protect-main.json` (+ `protect-dev.json` unless
   main-only). Private repo: nothing (guards + auto-revert apply).
6. Print the remaining manual step: install the CI-Bot App on the repo (if not org-wide).

Usage:
```bash
# env: CI_BOT_APP_ID, CI_BOT_APP_PRIVATE_KEY_PATH, (PYPI_API_TOKEN for group B)
scripts/bootstrap-repo.sh <owner/repo> <group:A|B|C|D|E> <public|private>
```

## Per-group placeholders to replace after bootstrap

| Group | Replace |
|------|---------|
| A python-docker | `ci.yml` `security-paths`; `release.yml` `image-name`; set `pip-install-cmd`/`test-cmd`, frontend/e2e toggles |
| B python-pypi | `ci.yml` `security-paths`; ensure `pyproject.toml` version; add `PYPI_API_TOKEN` secret |
| C docker-ha-addon | Search-and-replace `REPLACE_ME` across `ci.yml`/`release.yml`/`promote-dev-to-main.yml`/`tools/*.py` (image name, add-on dir name); delete `sync-addon-stable` in `release.yml` and the `push:` trigger in `promote-dev-to-main.yml` if the repo ships no add-on folder — see `templates/C-docker-ha-addon/README.md` |
| D infra-main-only | `build-image.yml` `IMAGE` + Dockerfile path |
| E ha-config | nothing in the workflows (the first promote creates `VERSION`); provide `secrets.yaml.example` |

## After bootstrap: verify

```bash
gh secret list --repo AutomationNexus/<repo>
gh api repos/AutomationNexus/<repo>/rulesets --jq '[.[].name]'   # public only
gh api repos/AutomationNexus/<repo> --jq '.default_branch'
```

Also verify the Claude layer before implementation:

```bash
git check-ignore -v .claude/agents/qa-gatekeeper.md  # should print nothing
python -m json.tool .claude/settings.json
```

Open Claude Code in the repo: `/agents` should list the group's roster and `/qa` should
invoke its real QA gate. Then open a test PR into dev (main for group D) and confirm CI +
auto-merge behave.
