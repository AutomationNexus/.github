# Group C — App + in-repo Home Assistant add-on (main-dev)

Template for a repo that is **both** a Docker app **and** a Home Assistant add-on
repository — the add-on folder(s) are thin wrappers (`FROM` your own published image) that
live directly in this repo, not a separate repo. This is the pattern proven in
production before it became a template, not the older separate-addon-repo layout.

CI/CD is provided by the org reusable workflows in `automationnexus/.github@v1`
(this repo only holds thin wrappers in `.github/workflows/`).

## Why one repo, not two

Home Assistant reads only a repository's default branch (`main`) and discovers **every**
add-on folder in it as a separately installable add-on — a repo can hold more than one
add-on. A user cannot "subscribe to a different branch", so the add-on folder has to live
on `main`, not in a separate repo or a branch. See Home Assistant's own add-on
documentation for the end-user-facing explanation.

## 1. Create an empty repo

Create an **empty** repo in the org — no README, no `.gitignore`, no licence:

```bash
gh repo create AutomationNexus/<your-repo> --private
```

## 2. Bootstrap (scaffolds the bundle + wires the repo)

Run in **Git Bash / WSL** from a clone of the org `.github` repo.
It composes this group's bundle (`templates/_shared/` + `templates/C-docker-ha-addon/`)
into the empty repo as its first commit on `main`, then does the wiring:

```bash
cd /c/Users/<you>/.../GitHub/.github

CI_BOT_APP_ID=4168350 \
CI_BOT_APP_PRIVATE_KEY_PATH="/c/Users/<you>/Downloads/automationnexus-ci-bot.<date>.private-key.pem" \
bash scripts/bootstrap-repo.sh AutomationNexus/<your-repo> C <private|public>
```

What it does: scaffolds the group bundle onto `main`, sets the CI-Bot App repo secrets, creates the `dev` branch, sets **`main`**
as the default branch (Group C is the one group where this differs from the other
main-dev groups — see "Why one repo, not two" above: Home Assistant's add-on-repository
feature reads whatever branch GitHub reports as default, with no way for a user to pin a
different one), and
(public only) applies the rulesets.

## 3. Replace placeholders

Search for `REPLACE_ME` across the repo and fill in:

| Placeholder | What |
|---|---|
| `REPLACE_ME` (image name, in `ci.yml`/`release.yml`) | `automationnexus/<your-image, lowercase>` -- Docker/GHCR rejects uppercase repository names |
| `REPLACE_ME_ADDON_DIR` | Your add-on folder name (holds `config.yaml`) |
| `REPLACE_ME_IMAGE_NAME` (in `tools/check_build_from.py`, `tools/sync_haos_addon.py`) | The image name segment inside `BUILD_FROM` |
| `src/REPLACE_ME` (in `ci.yml` `security-paths`) | Your app's source path |

## 4. Add your add-on folder, then PR into `dev`

Feature branch → PR to `dev` (auto-merge on green). From there:

- **App code change** → PR to `dev` (auto-merge on green); it ships in the next release.
- **App release** (version bump, promoted to `main`) → `release.yml` builds the image, then
  `sync-addon-stable` PRs the new pin to `dev`; merging that PR auto-fires the promote.
- **Add-on-only change** (`REPLACE_ME_ADDON_DIR/**`, no new app release) →
  `promote-dev-to-main.yml`'s `push: dev, paths:` trigger auto-fires; content lands on
  `main` immediately, with `bump-type: none` so it makes no new release (version stays unchanged — the add-on version is always bare
  `X.Y.Z`, no packaging-revision suffix). Existing installed users see it bundled at the
  next real release. When unreleased app code is also on `dev`, this promote takes it to
  `main` too, and `release.yml` then builds the image of the last tag again, without that code.

An app release starts by hand: run **Promote dev to main** and choose the `bump-type`
(`patch`, `minor` or `major`). Only the add-on promotes run by themselves.

## Notes / lessons learned (read before changing any of this)

- **`main` is a ruleset-protected branch.** A raw `git push` is rejected even from the
  CI-Bot App's bypass — the bypass covers required-check overrides on PR *merges*, not the
  `pull_request`-required rule itself. Every automated write here goes branch → PR → merge.
- **A promote's temp-branch snapshot of `main` can race** with another workflow (e.g. a
  concurrent release publish) pushing to `main` between the snapshot and the merge. The
  shared `promote-dev-to-main.yml` retries the whole cycle from a fresh snapshot up to 3
  times on conflict — don't remove that retry loop.
- CI ships with `has-addon-validate: false` — flip it to `true` once you've added
  `repository.yaml` and your add-on folder(s) (see the placeholder table above); the check
  fails on a fresh repo since there's no add-on metadata to validate yet.
- Private repo: protection is CI guards + `auto-revert: true` (already set). Public gets
  rulesets.

## Out of the box

This template ships a working, green-CI Python project as-is, before you replace anything:

- [x] `pyproject.toml` + `src/REPLACE_ME/` + `tests/test_smoke.py` — `pip install -e ".[dev]"` +
  `python -m pytest -q` pass unmodified. `security-paths: src/REPLACE_ME` already matches the
  stub package, so `bandit` passes too.
- [x] `has-addon-validate: false` by default — CI is green before you've added an add-on
  folder. Flip to `true` once `repository.yaml` + your add-on folder(s) exist.
- [x] `.gitignore`, `.githooks/pre-push`, `tools/install-githooks.cmd` — direct pushes to
  `dev`/`main` are blocked locally as well as by CI guards, once you run
  `tools\install-githooks.cmd`.
- [x] `CLAUDE.md` + `.claude/agents/qa-gatekeeper.md` + `.claude/settings.json` — open the
  repo in Claude Code, no bootstrap step needed.
- [x] `mkdocs.yml` + `docs/README.md` + `.github/workflows/docs.yml` — MkDocs Material site,
  deploys on push to `main` if GitHub Pages is enabled. Delete all three if you don't want docs.
- [ ] Rename `src/REPLACE_ME/` and fill in every other `REPLACE_ME*` placeholder (see table
  above) once you know your real package/image/add-on names.
