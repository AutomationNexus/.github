# CLAUDE.md — REPLACE_ME (Group D: Infra / image builder, main-only)

<!-- Replace REPLACE_ME above and the paragraph below once the repo is renamed. -->
Single-branch infra/image-builder repo. No `dev` branch — feature branches go straight to
`main` via PR. CI/CD via `automationnexus/.github@v1` reusable workflows.

> **Note on this file's location:** the org convention commits `CLAUDE.md`/`.claude/` on
> `dev` and strips them from `main`. This repo is **main-only** (no `dev` branch), so that
> mechanism doesn't apply — this file is committed directly on `main` as a documented
> exception. If a `dev` branch is ever
> added to a repo made from this template, revisit and move to the standard dev-only
> convention.

## Branch rules

- Main-only. Never push directly to `main` except via the `github-actions[bot]` actor
  (workflow promotion, if any exists). Use a feature branch and open a PR to `main` for
  all human changes.
- Start every task with `git status --short --branch` before edits.
- Enable local hook once per clone: `tools\install-githooks.cmd`.

## QA gates (run before every PR)

```
git status --short --branch
git diff --check
```
Add lint/build verification commands here once `build-image.yml.example` is renamed and
`IMAGE` is set (see README.md step 3).

## Subagents

| Agent | Use for | Model |
|-------|---------|-------|
| `qa-gatekeeper` | Branch policy + QA gate before PR | haiku |

Keep this repo's agent set minimal — an architect/reviewer/security-auditor is
over-engineering for a single Dockerfile/workflow surface. Add them only if this repo's scope
genuinely grows.

## Slash commands

`/execute` (apply plan + QA gate), `/qa` (QA gate), `/prepush` (PR readiness check).

This group deliberately does NOT ship the org-standard shared core team
(architect/reviewer/security-auditor). `compose-template.sh` skips the shared `.claude`
copy for group D as part of its intentional minimal-team policy.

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
- Never use `GITHUB_TOKEN` for cross-repo automation — only the CI-Bot GitHub App, if this
  repo ever needs cross-repo writes.

## Do not

- Do not add model/provider/router config anywhere in this repo. Claude Code talks
  directly to Anthropic with the operator's own account.
- Do not commit real values for `CI_BOT_APP_PRIVATE_KEY` or any `.env`-style secret.
