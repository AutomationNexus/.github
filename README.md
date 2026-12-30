# automationnexus/.github

Org-wide GitHub Actions reusable workflows, repo templates, and shared config for AutomationNexus.

## Reusable workflows (`.github/workflows/`, pin `@v1`)

| Workflow | Purpose | Key inputs / secrets |
|----------|---------|----------------------|
| `ci.yml` | Unified CI: guards + quick-checks + test + optional frontend/e2e/integration/security/ha/addon | `branch-model`, `auto-revert`, `runner-labels`, `heavy-runner-labels` (runner labels for test/frontend/e2e/integration; empty → `runner-labels`), `frontend-runner-labels` (frontend/e2e only; empty → `heavy-runner-labels`), `test-shards`/`e2e-shards` (parallel shards, default 1), `shard-coverage-path` (optional per-shard coverage hand-off), `shard-coverage-fail-under` (combined-coverage gate, default 0 = report only), `has-*`, `shellcheck-severity` (lowest severity that fails the check: `error`, `warning`, `info` or `style`; default `none` = only print), `shellcheck-exclude` (paths or globs to leave out), `secret-scan` (bool, default `false`; gitleaks over the new commits of a pull request, false positives go into the caller's `.gitleaks.toml` or `.gitleaksignore`), `ha-version` (Home Assistant version of the `has-ha-validate` check), `lint-paths`, `pyright-version` (exact pin; empty → pyright skipped — the default; runs `python -m pyright` in quick-checks, PRs only), `pyright-setup-cmd` (optional, runs just before pyright — e.g. install the project so imports resolve), `security-paths`, `pip-audit-requirements` (space-separated hash-pinned lock files; when set, pip-audit audits them and any known vulnerability fails the security job — empty → report-only audit of the runner, the default), `pip-audit-ignore-vulns` (ids to ignore, with the reason recorded at the caller), `pip-install-cmd`, `test-cmd`, `pre/post-test-cmd`, e2e-* (incl. `e2e-attempts`, `e2e-report-when`, `e2e-report-retention-days`), `spa-build-in-place` (build the SPA in test/e2e, no artifact), `artifact-store` · secrets: `ci-bot-app-id`, `ci-bot-app-private-key` |
| `auto-merge.yml` | Event-driven, single-shot merge via CI-Bot App once the gate workflows are green (never holds a runner waiting) | `main-only` (bool, default `false`; repo has no `dev` branch, so `feature→main` PRs are squash-merged the same way `feature→dev` PRs are), `runner-labels`, `pr-number` / `head-sha` (for `workflow_run` callers; empty → derive from the event), `gate-workflow-paths` (default: ci.yml + semgrep.yml) · secrets: `ci-bot-app-id`, `ci-bot-app-private-key`. Also fires best-effort delivery-board fast-path dispatches: on a PR opened/reopened against `dev` (In Review) and after a successful merge (per-issue for a `dev` merge, full-sweep for a `main` merge) |
| `promote-dev-to-main.yml` | Verifies dev CI, opens dev→main PR, waits for its CI, merges | `runner-labels`, `exclude-paths` (main-owned paths restored after a throwaway branch based on current main merges dev), `strip-dev-only-paths` (bool; deletes files matching `.github/dev-only-paths` from the promote branch, e.g. `CLAUDE.md`/`.claude/`), `bump-type` (`patch`/`minor`/`major`/`none`, default `patch`; bumps `pyproject.toml`'s version off the higher of the latest `vX.Y.Z` tag reachable on main and the version in main's file, folded into the promote branch), `dev-ci-wait-minutes` (number, default `5`; how long to wait for a running dev CI before the promote starts) · CI-Bot secrets. Also fires best-effort delivery-board full-sweep dispatches (Promote Pending, then Released) |
| `release-docker.yml` | Tag (from pyproject) → build/push GHCR → Release → Trivy | `image-name`, `platforms`, `tag_name`, `has-frontend`, `build-cache`, `build-cache-ref`, `trivy-cache`, `scan-report-retention-days`, `artifact-store`, `build-network`, `extra-floating-tag`, `build-timeout-minutes`, `has-validation` (deprecated, no effect; still accepted). Build & Push runs only when Prepare Release Tag succeeded with a non-empty tag and, with `has-frontend`, the frontend build succeeded, so a failed release never pushes an untagged `:latest` (#95). The image always gets the release tag; `latest` only when the release is the newest `vX.Y.Z` tag in the repository, and the bare major tag (e.g. `2`) only when it is the newest in that major, so rebuilding an older tag never moves them back (#115). Pre-release and other non-`vX.Y.Z` tags are ignored, and a release with such a tag gets neither (so a pre-release no longer gets an `X.Y.Z-rc` image alias either, only its own tag). The decision is made in Build & Push from the live tag list on `origin`, so re-running that job after a newer release still leaves the floating tags alone; the GitHub Release is marked Latest under the same rule. The GitHub Release body lists the tags actually pushed (#116) and records the pushed image digest, with a dated line for each rebuild that changed it |
| `release-pypi.yml` | Tag (from pyproject) → build wheel → PyPI upload (token) → Release | `has-frontend`, `spa-build-in-publish` (build the SPA in the publish job, no artifact), `tag_name` · secret: `pypi-api-token` |
| `semgrep.yml` | SAST scan | `runner-labels`, `fail-on-error` (bool, default `false`; fail on a finding of severity ERROR or a scan that did not work). Semgrep is pip-installed into a venv (PEP 668) rather than run as a `container:` job — a job-level container buys nothing for a single pip package |
| `docs.yml` | MkDocs Material → GitHub Pages | none |
| `add-to-project.yml` | Adds the triggering issue/PR to the org delivery Project (event-driven intake), then fires a best-effort `repository_dispatch` fast-path sync so the new issue's Status doesn't wait for `org-project-sync.yml`'s scheduled sweep | `project-url` (default `https://github.com/orgs/AutomationNexus/projects/1`), `runner-labels` · secrets: `ci-bot-app-id`, `ci-bot-app-private-key` |

Tag: `@v1` (stable) tracks the current release for this repo's own reusable workflows and composite actions; consumers may instead pin those to a commit SHA for stricter security.

How a change goes live, and how to take it back:

1. Open a pull request to `master`. A person reviews and merges it.
2. Write down the commit `v1` is at: `git fetch origin --tags --force && git rev-parse 'v1^{commit}'`.
3. Move the tag while no promote or release runs: `git tag -f v1 origin/master && git push -f origin refs/tags/v1`. Every repo uses the new version from its next run on.
4. Way back for all repos at once. First take every input that the old commit does not know, such as `dev-ci-wait-minutes`, out of the callers: an unknown input makes a caller fail at start. Only then move the tag back: `git tag -f v1 <old commit> && git push -f origin refs/tags/v1`.

### Action pinning

Every third-party action this repo's workflows and composite actions use is pinned to a full
40-character commit SHA with a trailing version comment, for example
`uses: actions/checkout@<sha> # v6.1.0`, never to a moving tag such as `@v6`. A retagged or
hijacked upstream release therefore cannot change what runs in the reusable workflows and
composite actions consumers call here, even though they run with the CI-Bot token. Local
(`./...`) references and `automationnexus/.github/...` references are exempt; those are
versioned by this repo's own `v1` tag. The `templates/` starter bundles follow the same rule,
and their base images are pinned by digest with the tag kept readable
(`python:3.11-slim@sha256:...`, the digest of the multi-arch index).

- **Refresh:** `.github/dependabot.yml` runs weekly and opens one grouped
  `chore(deps)` pull request for all `github-actions` updates, rewriting both the SHA and the
  version comment for pins that sit on a tagged release. The one pin on an untagged commit
  (`aquasecurity/trivy-action`, following its master branch) keeps its comment as written, so
  check it by hand when that update lands. It covers `/` (the workflows) and each
  composite-action directory; add a new composite action's directory there. It also moves the
  pins of the starter bundles, and each bundle ships its own `.github/dependabot.yml`, so a new
  repo keeps them fresh by itself. `templates/D-infra-main-only/.github/workflows/build-image.yml.example`
  is the exception: Dependabot does not read an `.example` file, so its pins are moved by hand
  here, and by Dependabot once a repo has renamed the file.
- **Enforcement:** `tests/test_action_pins.py` fails, naming `file:line`, on any third-party
  `uses:` that is not `owner/repo[/path]@<40 hex> # v...`, and checks the Dependabot config.
  `tests/test_templates.py` does the same for the starter bundles, and fails on an image there
  without a digest.
- **Adding an action:** resolve the tag to its commit (`git ls-remote --tags
  https://github.com/<owner>/<repo>`; use the `^{}` line for annotated tags) and write that
  SHA with the release as the comment.


**Runners (org-wide):** every `runner-labels` input defaults to the self-hosted ARC pool
(`["linux","x64","k3s","ubuntu-latest"]`). **Private repos** run everything there. **Public
repos** (`MediaRefinery`, `StackHull` and `.github` itself) run everything, promote and release
included, on GitHub-hosted standard runners, because the ARC runner group does not accept
public repos. They ask for a pinned version, never `ubuntu-latest`: `.github` and
`MediaRefinery` pin `["ubuntu-24.04"]`, `StackHull` pins its own version. The rule is recorded
as the `public-repo-ci-github-hosted` exception in `governance/registry.yml`, and
`ci-health.yml` turns red if a private repo's privileged job starts off ARC. Label matching
requires *all* labels, so a bare `runs-on: ubuntu-latest` silently resolves to GitHub's hosted
pool, although ARC also advertises that label; always use the JSON-array form.
`release-docker.yml` keeps a separate `publish-runner` input for the
image build/push job.

**Runtime overrides through the caller's repository variables (`vars`).** `ci.yml`
consults the **caller repository's** Actions variables at run time, so
stacked/wave branches pick them up without a wrapper commit: the shared workflow is
fetched from `@v1` at run start, while a wrapper copied into an old branch is not.

Precedence differs by setting:

- Runner labels: the caller's `inputs.*` value wins. `CI_FRONTEND_RUNNER_LABELS` is
  consulted only when `frontend-runner-labels` is empty (then before
  `heavy-runner-labels`/`runner-labels`). A repo that already sets
  `frontend-runner-labels` will not see the variable override it.
- Shard counts are the exception: `shard-plan` resolves
  `vars.CI_TEST_SHARDS || inputs.test-shards` (and the same for e2e), so a
  non-empty variable wins over the input.

`test` and `integration` routing deliberately stays input-only (no `vars`) for now.

Sharding adds informational check names: every PR now shows `ci / shard-plan`, and a
sharded caller also shows `ci / test-shard (n)` / `ci / e2e-shard (n)`. The gating names
stay `ci / test` and `ci / e2e` — those are the aggregate jobs, and rulesets and
`auto-merge.yml` should reference only them.

`e2e` no longer waits on `frontend`. With `spa-build-in-place` it builds the SPA itself;
otherwise it downloads the frontend job's artifact (best effort) and builds the SPA itself
when the artifact is not there yet. The two jobs now run in parallel and `ci / frontend`
still reports vitest/typecheck/build on its own.

### Build cache, scan, e2e and artifact-store inputs

Every input below defaults to the behaviour that existed before it, unless the table says otherwise.

| Input | Workflows | Default | Values / effect |
|-------|-----------|---------|-----------------|
| `build-cache` | `release-docker.yml` | `none` | `gha` = `type=gha` / `type=gha,mode=max`. `registry` = `type=registry,ref=<ref>`, exported with `mode=max,image-manifest=true,oci-mediatypes=true,ignore-error=true`. `none` = no cache. An unknown value fails the build step. |
| `build-cache-ref` | same | empty → `ghcr.io/<image-name>:buildcache` | The cache image for `registry`. The default is a tag on the package the job already pushes, so the existing `packages: write` covers it. Set it to share one cache image across runs. |
| `trivy-cache` | same | `false` | Passed to trivy-action's `cache`. **Behaviour change:** it used to be on (the action's default). From the ARC runners, restoring the ~1 GB GHA cache took ~4.6 min, while a fresh DB download takes ~23 s. |
| `scan-report-retention-days` | same | `14` | Retention of the Trivy report artifact on GitHub. |
| `build-network` | same | empty | `host` builds the image on the runner's own network, for a build that downloads packages in `RUN` steps on a runner whose Docker bridge network has no way out. The `RUN` steps can then also reach what listens on the runner's localhost. Empty = the bridge network. Any other value stops the run before a tag is made. |
| `extra-floating-tag` | same | empty | One more floating image tag, for example `stable`. It moves only when `latest` moves. `latest`, `buildcache`, a version (`v1`, `v1.2.3`), and a name that does not start with a letter or `_` stop the run before a tag is made. Do not use the tag of your own `build-cache-ref` either: the image and the cache would overwrite each other. |
| `build-timeout-minutes` | same | `45` | Time limit of the Build & Push job. The release tag exists before that job starts, so give a long build enough time. The floating tags are decided before the build: give the calling workflow a `concurrency` group, so that a slow older release cannot finish after a newer one and move them back. |
| `e2e-attempts` | `ci.yml` | `3` | How many times the e2e job runs `e2e-cmd`. Set `1` when the runner retries itself (Playwright `retries`). |
| `skip-fsync` | `ci.yml` | `true` | Preload libeatmydata (if the runner image ships it) in `test`, `integration` and `e2e`, so fsync is a no-op there. No effect where the library is absent. |
| `heavy-runner-labels` | `ci.yml` | empty → `runner-labels` | JSON label array for `test`, `frontend`, `e2e` and `integration`. Routing them to a larger pool (e.g. `["linux","x64","k3s","gh-runner-home"]`) keeps the small cloud pool free for the light jobs. There is **no automatic fallback**: if no runner matches, those jobs wait until one does. |
| `frontend-runner-labels` | `ci.yml` | empty → `heavy-runner-labels` → `runner-labels` | JSON label array for `frontend` and `e2e` only. Splits heavy work across pools: e.g. frontend/e2e on `["linux","x64","k3s","gh-runner-cloud"]` while `test`/`integration` stay on the larger pool, so neither pool idles while the other queues. When empty, the caller repo's `CI_FRONTEND_RUNNER_LABELS` variable is consulted before `heavy-runner-labels`. Same no-fallback rule. |
| `test-shards` | `ci.yml` | `1` | Number of parallel `test` shards (1–8). Each shard exports `CI_SHARD_INDEX` (1-based) and `CI_SHARD_TOTAL` to `$GITHUB_ENV` before `test-cmd`, so a caller's command (pytest-split, etc.) selects its slice. The aggregate `test` job keeps the `ci / test` check name and fails unless every shard succeeded. `shard-plan` resolves `vars.CI_TEST_SHARDS \|\| inputs.test-shards`, so a non-empty variable wins over this input. |
| `e2e-shards` | `ci.yml` | `1` | Same for `e2e`: `CI_SHARD_INDEX`/`CI_SHARD_TOTAL` before `e2e-cmd`; the aggregate `e2e` job keeps `ci / e2e`. The e2e report artifact name gains a `-shard-<n>` suffix only when there is more than one shard. `shard-plan` resolves `vars.CI_E2E_SHARDS \|\| inputs.e2e-shards`, so a non-empty variable wins over this input. |
| `shard-coverage-path` | `ci.yml` | empty | Coverage data files in coverage.py parallel format (e.g. `.coverage.*`). When set, every `test`/`e2e` shard stores them under a shard-suffixed artifact (honouring `artifact-store`), and the aggregate job downloads them all and runs `python -m coverage combine`. If the coverage of a shard is missing, that job names the shard; it fails when `shard-coverage-fail-under` is above 0 and warns when it is `0`. After "Re-run failed jobs" it takes the coverage of the other shards from the earlier attempts of the run. Empty (default) adds no steps. A coverage threshold moves to `shard-coverage-fail-under`; drop `--cov-fail-under` from the per-shard command so it is not weakened. |
| `shard-coverage-fail-under` | `ci.yml` | `0` | Minimum combined coverage percentage enforced by the aggregate `test`/`e2e` job after `coverage combine` (`coverage report --fail-under=<n>`). `0` (default) runs `coverage report` for visibility only, with no gate. Only used with `shard-coverage-path`. |
| `e2e-report-when` | `ci.yml` | `always` | `failure` uploads the e2e report only from a failed run. |
| `e2e-report-retention-days` | `ci.yml` | `7` | Retention of the e2e report artifact on GitHub. |
| `artifact-store` | `ci.yml` (e2e + security reports) and `release-docker.yml` (Trivy report) | `github` | `self-hosted` stores the report in the runners' S3-compatible self-hosted store. `auto` does that when `CI_S3_ENDPOINT` is set on the runner, else uses GitHub. Never used for the `spa-dist` hand-off. |

Other changes with no input:

- `docker/build-push-action` runs with `DOCKER_BUILD_RECORD_UPLOAD=false`, so it no longer uploads a `*.dockerbuildx` build-record artifact. The build summary still renders.
- Sharded jobs run with `fail-fast: false`, so every shard reports its result; the aggregate jobs (`ci / test`, `ci / e2e`) fail unless every shard succeeded.
- The `test`, `integration` and `e2e` jobs export `PYTEST_XDIST_AUTO_NUM_WORKERS` from the runner's cgroup CPU quota: `floor(quota/period)`, minimum 1, read from cgroup v2 `cpu.max` with a v1 `cpu.cfs_*` fallback. `pytest -n auto` then matches the pod limit instead of the node's CPUs. Nothing is exported when there is no quota, or when the variable is already set. The step never fails the job.
- The same jobs then preload `libeatmydata` (input `skip-fsync`, default on) when the runner image has it, which the ARC runner image does. It writes `LD_PRELOAD` to `$GITHUB_ENV` for the rest of the job, so `fsync`/`fdatasync` return at once. Job storage is ephemeral, so nothing durable is lost. On the home runner pool (6-8 ms per fsync), SQLite's commit syncs made Uploadarr's suite 4x slower than on the cloud pool. A job that really needs syncs (for example a durability test) sets `skip-fsync: false`.
- The `test-standards` timeout is 6 minutes (was 3).
- `release-docker.yml` records the pushed image's digest in the GitHub Release notes as one line, `Image digest: sha256:<hex> (<image>:<tag>)`. It is the digest Build & Push reports, which for a multi-arch build is the manifest-list digest that `docker pull <image>:<tag>` resolves to.
  - The release action replaces the whole notes body on every run, as before. Before it runs, the job reads the current notes and carries their `Image digest:` and `Rebuilt …:` lines over into the new body, so the action writes notes and record in one call; no step edits the release afterwards. Other hand edits to the notes are not kept.
  - A rebuild of the tag that produced a different image keeps the earlier lines and appends `Rebuilt <UTC date>: sha256:<old> → sha256:<new>`. A rerun with the same digest carries the lines over and adds none.
  - Every check runs before the release is written: a missing or malformed digest, a missing image reference, an unreadable digest line, or a `gh release view` that still fails after one retry stops the job and leaves the live notes, record included, as they were. There is no input, and no extra secret to configure.
  - "Re-run failed jobs" on an old run reuses that run's Build & Push outputs, so it records that run's digest, not what the tag points to now.
  - Verify with `docker buildx imagetools inspect <image>:<tag>`: its `Digest:` must match the newest recorded digest, which is the one on the last line: the right-hand side of the last `Rebuilt` line, or the `Image digest:` line if there was no rebuild.

**Self-hosted artifact store contract (an S3-compatible self-hosted store).** The runner pod supplies `CI_S3_ENDPOINT`, `CI_S3_ACCESS_KEY` and `CI_S3_SECRET_KEY`. It can optionally set `CI_S3_BUCKET` (default `ci-artifacts`; S3 bucket names need at least 3 characters), `CI_S3_REGION`, `CI_S3_NODE` and `CI_S3_CONSOLE_URL`. The runner image must also have `rclone` installed.

- The step masks both keys and copies with `rclone copy --no-traverse` to an on-the-fly `:s3:` remote.
  - The remote is configured only through `RCLONE_S3_*` env on the rclone call: provider `Other`, path-style addressing, and no bucket check or create.
  - So no config file is written, and the keys never appear on a command line.
- Files go to `<bucket>/reports/<repo>/<run_id>-<run_attempt>/<artifact-name>/`. A single file lands as a file in that prefix; a directory's contents land under it.
- The step then writes the object path, the node and the console URL to the job summary.
- Expiry comes from the bucket's lifecycle rule. The `*-retention-days` inputs apply to the GitHub store only.
- When `rclone` or the credentials are missing, the step emits a warning and stores nothing. It does not fall back to GitHub. For the Trivy report, the scan result is then summarized in the run summary, as on a failed GitHub upload.
- Like the GitHub upload it replaces, the step is `continue-on-error`.

## Composite actions (`.github/actions/`)

| Action | Purpose | Key inputs / secrets |
|--------|---------|----------------------|
| `dispatch-project-sync` | Mints a `.github`-scoped CI-Bot token and fires a best-effort `repository_dispatch` (`project-sync`) at `automationnexus/.github`, triggering `org-project-sync.yml`'s near-instant targeted-sync fast path instead of waiting for its scheduled sweep. A failed dispatch degrades to a `::warning::`, never a step/job failure. | `repo`, `issue-numbers` (space-separated) or `full-sweep: "true"` · secrets: `ci-bot-app-id`, `ci-bot-app-private-key` |

Reference via the full path — composite actions resolve `owner/repo@ref`, unlike reusable *workflow* files, which run in the caller's own context: `uses: automationnexus/.github/.github/actions/dispatch-project-sync@v1`.

Full delivery-board reference: [`docs/org-project.md`](docs/org-project.md); human quickstart: [`docs/board-guide.md`](docs/board-guide.md).

## Authentication model

- **CI-Bot GitHub App** (`AutomationNexus CI Bot`, app id `4168350`) performs all merges/promotions/
  cross-repo syncs. App-token pushes cascade to downstream workflows (unlike `GITHUB_TOKEN`).
  Stored secret names are uppercase: `CI_BOT_APP_ID` + `CI_BOT_APP_PRIVATE_KEY`. Reusable workflow
  callers may expose them through lowercase aliases such as `ci-bot-app-id` and
  `ci-bot-app-private-key`; those aliases are not different credentials. Credentials may be
  repository secrets on `.github` or selected organization secrets, and the App must be installed
  on every repository it accesses.
- **No PATs.** The old `REPO_DISPATCH_PAT` is fully removed. Scope App tokens to the repositories
  and permissions required by the job; revoke the old key and rotate by updating the secret value
  locally, then verify a dry run before enabling mutations. The project sync requests up to 1,000
  open PRs per repository and ignores cross-repository or non-`AutomationNexus` PRs. Never print
  or commit secret values.
- **PyPI**: token-based (`PYPI_API_TOKEN`) because PyPI OIDC trusted publishing rejects reusable
  workflows. Docker/GHCR uses the built-in `GITHUB_TOKEN`.

## Branch protection

- **Public repos**: rulesets `protect-dev` / `protect-main` with the CI-Bot App as bypass actor — see
  `rulesets/` (canonical; `.github/rulesets/` is the original copy kept for reference).
- **Private repos** (GitHub Free can't use rulesets): CI guards + `auto-revert: true` in `ci.yml`.

### Auto-merge mechanism (org-wide) and the native `allow_auto_merge` setting

Consumer-repo PRs are merged by `auto-merge.yml`: it mints a CI-Bot GitHub App token,
evaluates the gate workflows' runs for the PR's current head SHA **once**, and — if they
are all green — immediately runs `gh pr merge --squash`/`--merge`. This is a direct
CI-Bot-driven merge, **not** GitHub's native auto-merge queue. That path works uniformly
across public and private repos on the org's **GitHub Free** plan.

**Event-driven, single-shot (2026-12-01).** The job no longer polls while holding a
self-hosted runner for the whole CI duration (8–20 min per qualifying PR). Each invocation
resolves the PR, evaluates once, and exits: merge when green, fail when any gate run
failed, exit 0 when something is still pending (a later completion re-invokes it) or when
the event is stale (PR head moved). So the consumer wrapper **must** re-invoke on gate
completion — this is the canonical wrapper shape:

```yaml
on:
  pull_request_target:
    types: [opened, reopened, synchronize, ready_for_review]
    branches: [dev, main]
  workflow_run:
    # The run `name` of each gate workflow: an unnamed ci.yml reports its path,
    # a file with `name: Semgrep` reports "Semgrep". Callers may list both forms.
    workflows: ["CI", "Semgrep", ".github/workflows/ci.yml"]
    types: [completed]

concurrency:
  group: auto-merge-${{ github.event.pull_request.number || github.event.workflow_run.head_sha }}
  cancel-in-progress: false

jobs:
  auto-merge:
    uses: automationnexus/.github/.github/workflows/auto-merge.yml@v1
    secrets: { ci-bot-app-id: ..., ci-bot-app-private-key: ... }
```

**Public repositories (2026-12-02).** GitHub now blocks the `pull_request_target`
event by default in public repositories unless an Actions event policy allows it;
affected runs end in `startup_failure` with zero jobs and an annotation saying so. A
**public** consumer repo must omit that trigger from its wrapper and keep
`workflow_run` only — the completion event is what performs every merge anyway.
MediaRefinery's wrapper does this (PR #68). Private repos are unaffected and keep the
canonical shape above. A public repo derived from a template needs the same edit.

No `with:` is needed: the shared workflow derives the PR and head SHA from the
caller's event payload (`pull_request.head.sha` or `workflow_run.head_sha`, then
`commits/{sha}/pulls`). The `pr-number` / `head-sha` inputs exist only for a
caller whose event carries neither — passing them against an older `@v1` fails
at workflow startup because that version does not declare them.

`gate-workflow-paths` is what the evaluation treats as the gate (default
`.github/workflows/ci.yml` + `.github/workflows/semgrep.yml`): a PR workflow outside it
can neither block nor authorize a merge. A repo that adds a new required PR check must
add that workflow to both the wrapper's `workflow_run.workflows` and
`gate-workflow-paths`. Callers that only trigger on `pull_request_target` (the pre-2026-12-01
shape) still evaluate early but will simply never re-evaluate after checks finish — they
must add the completion trigger.

The GitHub-native **Allow auto-merge** repo setting (Settings → General → Pull Requests) is
a different thing entirely, and is intentionally kept **off and unmanaged** org-wide:

- It is not used by `auto-merge.yml` or any other workflow — nothing in this org checks or
  depends on its value.
- On GitHub Free it can only be *enabled* on public repos (private-repo native auto-merge
  needs a paid plan), so it could never be turned on uniformly across all active org repos
  anyway.
- As of 2026-07-16 (#35) all then-existing repos read `allow_auto_merge=false` — the
  public repos were switched off to match the private repos that already defaulted to off.
  `scripts/bootstrap-repo.sh` now sets it
  explicitly to `false` on every newly bootstrapped repo so new repos stay consistent
  without needing a follow-up audit.
- Finding this flag off on any repo (including a public one) is the expected, normalized
  state — not drift to fix.

### This repo's own `master` merges

The `protect-master` ruleset covers `master`. What its file, `rulesets/protect-master.json`,
enforces:

- A change needs a PR and the green checks that the file names. Deleting the branch and
  force-pushing are blocked.
- **No approval is required** (`required_approving_review_count: 0`) — a solo-owner org can't
  self-approve on GitHub.
- **Nobody may bypass it**: the bypass list is empty, and the CI-Bot App has to keep these rules
  like everyone else.

So "a human merges" below is a **working rule, not a technical lock**: the CI-Bot, or anyone who
holds its token or another token with write access, can still merge their own PR once the checks
are green. Whether an approval becomes required is open for the owner to decide.

The working rule for people, agents and workflows in `.github`:

- A human reviews the PR, then merges it manually (`gh pr merge`, or the web UI's **Merge**
  button) once required checks pass. `.github`'s native **Allow auto-merge** setting is off
  like every other repo in the org (see above) — there is no "Enable auto-merge" click
  available here, by design.
- **No bot auto-merge here.** Consumer repos use `auto-merge.yml` (CI-Bot merges `dev` PRs
  after green); `.github` deliberately does not — it owns every shared workflow and holds
  the CI-Bot key, so a person stays in the loop on every change to it.
- CI-Bot is not used to approve or merge `.github` PRs, or to push to `master`, and no
  agent/session may auto-approve or self-merge them.

## CI/CD flow

```
feature → PR to dev → ci.yml (guards/lint/test/…) + semgrep → auto-merge (CI-Bot, after green) → dev
promote-dev-to-main (CI-Bot): dev CI green → dev→main PR → its CI green → merge
main push → release-{docker|pypi}.yml → tag (from pyproject) → publish → GitHub Release
```

### Promotion reconciliation

When `exclude-paths`, `strip-dev-only-paths`, or a version bump requires a temporary
promotion branch, it starts at the current `main` snapshot and merges `dev` into it.
Ordinary overlapping content follows `dev`; `exclude-paths` are then restored from
`main`, dev-only paths are removed, and the workflow-owned version bump is applied.
The branch is rebuilt from fresh refs if `main` moves while it is being promoted.
Run the isolated regression suite with:

```bash
python -m unittest tests/test_promote_reconcile.py
```

The temporary branch is `sync/publish-main-promote-<run>-<n>`. It is used whenever
`exclude-paths`, `strip-dev-only-paths: true` or `bump-type` other than `none` is set, because
the reconciliation or version commit has to reach `main` through a PR like every other change,
also when the CI-Bot makes it. (Earlier notes say a direct push was rejected even for the
CI-Bot, although the ruleset files here name it as a bypass actor. Do not rely on either; use
the PR.)

### Auto-versioning (`bump-type`)

`promote-dev-to-main.yml` takes a `workflow_dispatch` input `bump-type`: `patch` (default),
`minor` or `major`. It computes the next `X.Y.Z`:

- Source of truth: the latest `vX.Y.Z` git tag reachable on `main`. Fallback: the repo's version
  source below; then `0.0.0` for a first-ever release.
- **patch**: `Z += 1`, wrapping: once `Z` would exceed `99`, `Y += 1` and `Z` resets to `1`.
- **minor**: `Y += 1`, `Z` resets to `1`.
- **major**: `X += 1`, `Y` and `Z` reset to `1`.

Two version sources feed that math, selected per repo by the promote input that is set; StackHull
uses neither:

- **pyproject-scoped** (the default): `bump-type` alone. The version is read from and written to
  `[project].version` in `pyproject.toml` on the promote branch, and `release.yml` /
  `release-docker.yml` / `release-pypi.yml` take the release tag from that field on a `main` push.
  Scope: MediaRefinery, Uploadarr, Memberarr.
- **StackHull** uses the same promote workflow with `bump-type: none`, so no version is computed. A
  pull request on `dev` prepares the release first (version, release notes, changelog), the promote
  carries it to `main` as it is, and a human then pushes the `vX.Y.Z` tag that starts its repo-local
  `release.yml`. Never use `patch`, `minor` or `major` there: they count from the last tag and would
  overwrite a prepared minor or major version.
- **version-file-scoped**: `bump-type` plus the `version-file` input (e.g. `VERSION`), a bare
  `X.Y.Z` file for a repo with no Python package. `promote-reconcile.py` creates the file if it
  does not exist, with the same math and the same `0.0.0` seeding, so nothing is seeded by hand.
  `release-tag.yml` reads the file on a `main` push and cuts the `vX.Y.Z` tag and GitHub Release
  (no build or publish job). Scope: HomeAssistant, MikroTik_Systems, Proxmox_Systems.

The promote PR title gets a `(Minor)` or `(Major)` suffix for visibility; the dispatch input, not
the title, drives the bump. **Never hand-edit a version in `pyproject.toml` or `VERSION`**; the
one exception is the release pull request in StackHull.

The starter bundles for groups A and B carry the same wrappers for new repos. Having a
`pyproject.toml` does not put a repo in this scope: group C ships one for its own build and test
tooling, and its promote wrapper passes no `bump-type`.

## New repos

- **Full guide**: [`docs/new-repo-guide.md`](docs/new-repo-guide.md) — create an empty repo, then the
  `scripts/bootstrap-repo.sh` one-shot that scaffolds the starter bundle and wires branches, default
  branch, secrets, and protection.
- **Starter bundles**: `.github/templates/<group>/` — canonical bundles, not live repos (the five
  `template-*` repos were removed on 2026-12-21). `scripts/compose-template.sh <group> <dir>` composes
  `templates/_shared/` + `templates/<group>/` into a directory; `bootstrap-repo.sh` uses it for an
  empty repo's first commit on `main`.
  - `A-python-docker`, `B-python-pypi`, `C-docker-ha-addon`, `D-infra-main-only`, `E-ha-config`
  - See `templates/README.md` for the group table and per-group setup; `tests/test_templates.py`
    checks the bundles on every PR here.

## AI tooling

The org uses **Claude Code**. Convention: `CLAUDE.md` and
`.claude/agents|commands|settings.json` are **committed on `dev`**, stripped from `main`
by `.github/dev-only-paths`; only `CLAUDE.local.md` and `.claude/settings.local.json` are
gitignored (personal, never shared). No model/provider/router config lives in any repo —
Claude Code talks directly to Anthropic with the operator's own account.

See [`docs/ai-migration.md`](docs/ai-migration.md) for the full decision record, model-tier
mapping, and per-repo rollout status.

### Governance

The AI agent organization (org-tier + per-repo teams), the human GitHub teams that
actually hold permissions, repository ownership, and every documented exception are
tracked in [`governance/registry.yml`](governance/registry.yml) — the single source of
truth, which also groups every repo into one of three domains (platform,
cognitivesystems, apps) with an owning team each. Read [`governance/README.md`](governance/README.md) first for terminology and
the human-vs-AI distinction (AI agents hold no GitHub permissions or team membership;
only `human_teams` do), then [`governance/organogram.md`](governance/organogram.md) for
the rendered hierarchy and repo/team/task matrix, and
[`governance/conformance.md`](governance/conformance.md) for the full per-repo
conformance record (expected vs. actual agents/commands, routing correctness, drift,
and confirmed exceptions, as of the 2026-07 audit pass). Validate the registry and every
agent/command file against it with:

```bash
python scripts/validate-governance.py [--live]
```

`--live` additionally cross-checks the registry against real GitHub state (default
branches, teams, rulesets); failures there are reported as `permission-limited`, not
errors, when the query itself is unauthorized rather than the state being wrong.

Scenario fixtures assert routing, required agents, confirmation points, and expected
artifacts for realistic task shapes (trivial fix, multi-domain feature, shared-workflow
rollout, security-sensitive change, promote, new-repo scaffold, collision, and
permission-limited query) against the real registry — read-only, no dispatch:

```bash
python -m unittest tests/test_governance_scenarios.py
```
