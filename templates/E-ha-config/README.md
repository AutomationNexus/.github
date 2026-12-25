# Group E — Home Assistant config (main-dev)

Template for a Home Assistant configuration repo. Matches HomeAssistant.

CI/CD is provided by the org reusable workflows in `automationnexus/.github@v1`
(this repo only holds thin wrappers in `.github/workflows/`).

---

## 1. Create an empty repo

Create an **empty** repo in the org — no README, no `.gitignore`, no licence:

```bash
gh repo create AutomationNexus/<your-repo> --private
```

## 2. Bootstrap (scaffolds the bundle + wires the repo)

Run in **Git Bash / WSL** from a clone of the org `.github` repo.
It composes this group's bundle (`templates/_shared/` + `templates/E-ha-config/`)
into the empty repo as its first commit on `main`, then does the wiring:

```bash
cd /c/Users/<you>/.../GitHub/.github

CI_BOT_APP_ID=4168350 \
CI_BOT_APP_PRIVATE_KEY_PATH="/c/Users/<you>/Downloads/automationnexus-ci-bot.<date>.private-key.pem" \
bash scripts/bootstrap-repo.sh AutomationNexus/<your-repo> E <private|public>
```

| Input | What | Example |
|------|------|---------|
| arg 1 | `owner/repo` of your new repo | `AutomationNexus/MyHAConfig` |
| arg 2 | group letter | `E` |
| arg 3 | visibility | `private` or `public` |
| env `CI_BOT_APP_ID` | CI-Bot App id | `4168350` |
| env `CI_BOT_APP_PRIVATE_KEY_PATH` | path to the App `.pem` | your Downloads path |

What it does: scaffolds the group bundle onto `main`, sets the CI-Bot App repo
secrets, creates `dev` as default, and (public only) applies the rulesets.

## 3. Add files

- `configuration.yaml` + `secrets.yaml.example` ship with a minimal valid stub (see "Out of
  the box" below) — replace with your real config. The HA validate job copies
  `secrets.yaml.example` to `secrets.yaml` automatically.

## 4. Edit config, then PR into `dev`

Feature branch → PR to `dev` (auto-merge on green). Promote dev→main with the
**Promote dev to main** workflow. It raises the version in `VERSION` (and creates that file the
first time); `release.yml` then makes the `vX.Y.Z` tag and the GitHub Release.

## Notes

- CI runs HA config check (`has-ha-validate: true`) and yamllint (`has-yaml-lint: true`).
- Usually private on Free → protection is CI guards + `auto-revert: true` (already set).
  If public, the bootstrap applies rulesets instead.
- A release is a tag with a GitHub Release; nothing is built or published.

## Out of the box

This template ships a minimal valid Home Assistant config, not an empty repo — CI passes
unmodified:

- [x] `configuration.yaml` (bare `default_config:` + empty `automations.yaml`/`scripts.yaml`/
  `scenes.yaml`) — passes the `ha-validate` job's `check_config` and `.yamllint.yml`-relaxed
  `yamllint .` as shipped.
- [x] `secrets.yaml.example` — copied to `secrets.yaml` automatically by CI.
- [x] `.gitignore`, `.githooks/pre-push`, `tools/install-githooks.cmd` — direct pushes to
  `dev`/`main` are blocked locally as well as by CI guards, once you run
  `tools\install-githooks.cmd`.
- [x] `CLAUDE.md` + `.claude/agents/qa-gatekeeper.md` + `.claude/settings.json` — open the
  repo in Claude Code, no bootstrap step needed.
- [ ] Replace the stub config with your real one (step 3 above).
