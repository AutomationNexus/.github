# CLAUDE.md — REPLACE_ME (Group C: App + in-repo HA add-on)

<!-- Replace REPLACE_ME above and every REPLACE_ME* placeholder below once the repo is
     renamed and the add-on folder(s) are named — see README.md step 3. -->
Docker app that is also a Home Assistant add-on repository — the add-on folder(s) are
thin wrappers (`FROM` this app's own published image) living directly in this repo. CI/CD
via `automationnexus/.github@v1` reusable workflows.

## Conventions

- App package: `src/REPLACE_ME/`. Tests: `tests/`.
- Add-on folder: `REPLACE_ME_ADDON_DIR/` (stable).
  Each `config.yaml` defines `options`/`schema`/`version`/`slug` (slug must match the
  folder name); mirror every `options` key in `schema` with the correct HA type.
- **Never hand-edit `version:` or `CHANGELOG.md` in an add-on folder** once versioning
  automation is wired up (see `automationnexus/.github`'s `workspace/CLAUDE.md` and the shared
  workflows' README for the full versioning-cascade pattern).

## Branch policy

- `dev` (default) → `main` via the **Promote dev to main** GitHub Actions workflow (also
  fires automatically for add-on-only changes — see README.md). Never push directly to
  `dev` or `main`.
- Start every task with `git status --short --branch` before edits.
- Enable local hook once per clone: `tools\install-githooks.cmd`.

## QA gates (run before every PR)

```
git status --short --branch
pip install -e ".[dev]"
python -m pytest -q
git diff --check
```
Once `has-addon-validate: true` is flipped on (after adding `repository.yaml` + add-on
folder(s)), also run: `python tools/validate_ha_addon.py`, `python tools/check_build_from.py`.

## Subagents

| Agent | Use for | Model |
|-------|---------|-------|
| `architect` (high effort) | Design/boundaries/release risk — before implementing | sonnet |
| `qa-gatekeeper` | Local QA gate (incl. add-on validation) — pass/fail only, no edits | haiku |
| `reviewer` | Independent review before PR | sonnet |
| `security-auditor` (high effort) | Secrets, workflow changes, dependency risk | sonnet |

This is the org-standard shared core (sourced from `automationnexus/.github`
`templates/_shared/.claude/`; this group overlays its own add-on-aware
`qa-gatekeeper`/`qa`). Add domain engineers (`addon-engineer`, and e.g. `mqtt-engineer`)
once the repo has real scope — this bundle's own `.claude/agents/` is the dual-domain
(app + add-on) pattern to copy.

## Slash commands

`/execute` (build pipeline), `/qa` (QA gate), `/prepush` (PR readiness check),
`/release` (dev→main promotion).

## Workspace and worktree hygiene

- Do repo work on a feature branch inside the repo clone; never push to `dev`/`main`/`master`.
- Pending work must live in a **pushed branch**. A local worktree or scratch directory is
  disposable only once its branch is merged — don't leave stale worktrees, artifact directories,
  or orphan files in the workspace base.
- Once its pull request is merged, remove the worktree you made in this session with
  `git worktree remove`, never with `--force`. Git deletes ignored files without a word, so look
  first: `git status --short --ignored`, and `find . -mindepth 2 -name .git` for nested
  repositories or worktrees. Ignored things you built yourself (`node_modules`, `.venv`, caches)
  may go. If there is anything else you did not create in this session, or git refuses, keep the
  worktree and report it.
- Never run ad-hoc cleanup of another session's state (`git worktree remove`, `git clean`,
  `rm -rf`, force checkout). All other cleanup happens only through the platform desk's
  `/clean-workspace`: scan → per-repo read-only consult → exact-list human confirmation →
  apply → verify.
- Uncommitted work is never cleaned; report it in the result envelope and it is kept.
- The workspace base's target state is only repo clones (in domain folders) + `_worktrees/` +
  `.claude/` + `CLAUDE.md`.

## Shared CI — do not inline

- **Never inline or fork `automationnexus/.github` reusable-workflow logic** into this
  repo's own workflow files. Always call it via
  `uses: automationnexus/.github/.github/workflows/<name>.yml@v1`.
- If this repo needs CI behavior the shared workflow doesn't support, add a generic input
  to the shared workflow (contribute it to `automationnexus/.github`), never a local
  copy/paste workaround.
- Never use `GITHUB_TOKEN` or a personal access token for cross-branch or cascade
  automation (promote, release) — only the CI-Bot GitHub App.

## Do not

- Do not add model/provider/router config anywhere in this repo. Claude Code talks
  directly to Anthropic with the operator's own account.
- Do not commit real values for `CI_BOT_APP_PRIVATE_KEY` or any `.env`-style secret.
