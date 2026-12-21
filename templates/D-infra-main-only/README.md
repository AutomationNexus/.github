# Group D — Infra / image builder (main-only)

Template for a single-branch infra/image-builder repository.
No `dev` branch, no promote — feature branches go straight to `main` via PR.

CI/CD is provided by the org reusable workflows in `automationnexus/.github@v1`.

---

## 1. Create an empty repo

Create an **empty** repo in the org — no README, no `.gitignore`, no licence:

```bash
gh repo create AutomationNexus/<your-repo> --private
```

## 2. Bootstrap (scaffolds the bundle + wires the repo)

Run in **Git Bash / WSL** from a clone of the org `.github` repo.
It composes this group's bundle (`templates/_shared/` + `templates/D-infra-main-only/`)
into the empty repo as its first commit on `main`, then does the wiring:

```bash
cd /c/Users/<you>/.../GitHub/.github

CI_BOT_APP_ID=4168350 \
CI_BOT_APP_PRIVATE_KEY_PATH="/c/Users/<you>/Downloads/automationnexus-ci-bot.<date>.private-key.pem" \
bash scripts/bootstrap-repo.sh AutomationNexus/<your-repo> D <private|public>
```

| Input | What | Example |
|------|------|---------|
| arg 1 | `owner/repo` of your new repo | `AutomationNexus/MyInfra` |
| arg 2 | group letter | `D` |
| arg 3 | visibility | `private` or `public` |
| env `CI_BOT_APP_ID` | CI-Bot App id | `4168350` |
| env `CI_BOT_APP_PRIVATE_KEY_PATH` | path to the App `.pem` | your Downloads path |

What it does (group D): scaffolds the group bundle onto `main`, sets the CI-Bot App
repo secrets and (public only) applies the `protect-main` ruleset. It does **not** create a `dev` branch (main-only model).

## 3. For an image builder

Rename `.github/workflows/build-image.yml.example` → `build-image.yml` and set
`IMAGE` + the Dockerfile path.

## 4. Add your code, then PR into `main`

`branch-model: main-only` — feature branches → PR to `main`. Image push uses the built-in
`GITHUB_TOKEN` (no extra secret).

## Out of the box

- [x] `ci.yml` ships with no `lint-paths`/`pip-install-cmd`/`test-cmd`/`has-security` set, so
  the guard/hygiene jobs run and pass immediately — lint/test/security jobs simply don't fire
  until you add code and set those inputs. Nothing to fix before your first PR.
- [x] `.gitignore`, `.githooks/pre-push`, `tools/install-githooks.cmd` — direct pushes to
  `main` are blocked locally as well as by CI guards, once you run `tools\install-githooks.cmd`.
- [x] `CLAUDE.md` + `.claude/agents/qa-gatekeeper.md` + `.claude/settings.json` — open the
  repo in Claude Code, no bootstrap step needed. Main-only, so `CLAUDE.md`/`.claude/` are
  committed directly on `main` (documented exception, see `CLAUDE.md`).
- [ ] Rename `build-image.yml.example` → `build-image.yml` and set `IMAGE` (step 3 above) once
  you're ready to build/push an image.
