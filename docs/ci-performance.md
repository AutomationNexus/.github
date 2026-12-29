# CI performance: what was measured, what changed, and how to tune it

Date: 2026-12-06. This is the cleaned summary of the CI speed audit. Numbers marked *measured*
come from GitHub's runs/jobs API; *projected* numbers are arithmetic on those inputs and still
need a longer sample.

## Where the time goes

A single CI run never took two hours. A green StackHull (then named CognitiveSystems) pull-request run sat at a median
of 11.4 minutes and a p90 of 24.5 minutes before this work; Uploadarr was 13.5 / 24.2. The "two
hours" was pull-request **lead time** (CS p90 233 minutes), and only ~30 % of that had CI running:
the rest was reruns (median 2, p90 5 runs per PR) and time between runs.

Inside a run, the cost was serial structure, not CPU:

- a `frontend → e2e` gate that serialised two jobs which do not depend on each other;
- unsharded long suites (CS pytest ~8 min on one pod, Uploadarr Playwright ~6.5 min serially);
- one ~190 s serial visual file on a 4-CPU pod using about one core;
- per-job tool setup repeated on every run (Node download, Playwright browser download);
- bursts: when several repos push at once, the heavy lane queues and every pod on a node
  competes for the same physical cores.

## What changed

| Change | Where | Effect |
|---|---|---|
| Node 22/24 and npm Playwright Chromium baked into the runner image | `ghostkernel-core/ARCRunner` | `setup-node` 13 s and `playwright install` ~2 s (measured on the run of 2026-12-06 19:57) |
| `frontend → e2e` gate removed; e2e builds the SPA itself or downloads the artifact and falls back to building | shared `ci.yml` | e2e starts immediately instead of after frontend |
| `test-shards` / `e2e-shards` inputs, each shard exporting `CI_SHARD_INDEX` / `CI_SHARD_TOTAL` | shared `ci.yml` | CS pytest ×2, Uploadarr e2e ×3 |
| Routing and shard counts readable from the caller repo's `vars` | shared `ci.yml` | a setting reaches stacked PRs whose branch predates the wrapper change |
| Aggregate `ci / test` and `ci / e2e` keep the original check names | shared `ci.yml` | `auto-merge.yml` and rulesets key on the same names |
| CS visual gate split into three files, visual project using two workers | StackHull `frontend/` | local run: 44 passed in 6.3 min vs ~14 min for the single file |
| pytest-split dependency | StackHull, Uploadarr | each shard selects its slice; no durations file required |

Nothing was removed from the gates: every security scan, test, axe scan and coverage threshold
runs as before. Coverage gates are enforced on the aggregate job after `coverage combine`.

## Measured results (2026-12-06 evening, two worker pods)

| Run | Span | Notes |
|---|---|---|
| CS #939 (both PRs at once) | 17.0 min | 3 heavy pods on one 6-vCPU node for much of it; e2e 13.7 min, 76/76 passed, no retries |
| UA #290 (same window) | 15.7 min | e2e shards 400/262/200 s under the same contention |
| CS #940 (quieter pool) | ~9.4 min | e2e 9.0 min (76/76), test shards 5.1/5.4 min, frontend 4.7 min, shard queue ~40 s |

- The 17-minute burst run is **capacity arithmetic**: three pods each allowed 4 CPU on a node
  with 6 vCPU (on 4 physical cores shared with a production VM) is ~2× oversubscription. It is
  not a workflow defect, and no workflow change can remove it without more compute.
- On a quiet pool the same stack puts CS near the ≤ 12-minute p90 target and roughly halves the
  Python suite. The projected steady state is 6–7 minutes once the test suite is the only job
  left on the critical path.
- The `vars` routing path is still unproven on a stacked PR: no wave-branch run has happened
  since the variables were set. Verify on the next one that `frontend`/`e2e` land on the cloud
  lane while the branch's wrapper lacks the input.

## How to tune a repo

Shard counts and routing are inputs on the shared workflow. The caller's repository variables
work without a wrapper edit, but not in the same way: for the shard counts the variable wins,
for the frontend and e2e runners the input `frontend-runner-labels` wins. (StackHull has its own `ci.yml` and reads neither.)

| Variable / input | Values | Default |
|---|---|---|
| `CI_FRONTEND_RUNNER_LABELS` | JSON label array for frontend and e2e | used only when the wrapper sets no `frontend-runner-labels` |
| `CI_TEST_SHARDS` / `test-shards` | 1–8 | 1 |
| `CI_E2E_SHARDS` / `e2e-shards` | 1–8 | 1 |

A caller command selects its slice itself; the shared workflow only exports `CI_SHARD_INDEX`
(1-based) and `CI_SHARD_TOTAL` before the command runs. pytest selects with
`--splits "$CI_SHARD_TOTAL" --group "$CI_SHARD_INDEX"` (pytest-split); Playwright projects that
split by file can use the same variables.

Guidance from the measurements:

- Shard where the shards land on **different physical cores**, not merely different pods: two
  pods on one oversubscribed node finish no sooner than one, they only queue.
- Do not add pods during a burst; the burst is the time the lane is already short of cores.
- Split a single long serial spec file (or project) before sharding it across pods — that reuses
  the pod's idle cores instead of asking for another pod.
- Keep the aggregate check names (`ci / test`, `ci / e2e`) unchanged; the merge automation and
  rulesets depend on them.

## Rollback

- Shared workflow behaviour: re-point `v1` in `automationnexus/.github` at the previous merge
  commit (human-confirmed).
- Per-repo: set the shard counts back to 1 through the repository variables — no wrapper PR
  needed, and it applies to stacked PRs immediately.
- StackHull visual split: revert that commit to restore the single file.

## Public repos on GitHub-hosted runners

MediaRefinery and this repo's own `self-ci.yml` run the shared `ci.yml` jobs on
GitHub-hosted standard runners (`"ubuntu-24.04"`, free and unmetered for public
repos) instead of the ARC pools. The token-using `auto-revert` job does not move.
The org's self-hosted runner group no longer accepts public repositories
(`allows_public_repositories=false`), so public-repo promote and release also run
GitHub-hosted: MediaRefinery's `promote-dev-to-main.yml` and `release.yml` and
StackHull's `promote-dev-to-main.yml` ask for `["ubuntu-24.04"]`, and
`ci-health.yml` runs on `ubuntu-24.04`, sweeps every active repo of
`governance/registry.yml`, and exempts public repos from its
privileged-jobs-on-ARC gate (private repos still fail the digest off ARC). Since
2026-12-21 it tells ARC from hosted by the runner group (`default` vs `GitHub
Actions`); ARC jobs carry only the labels the workflow asked for, so the old
`self-hosted` label test misread every ARC job as off-ARC. It also warns about a repo
without the workflow that puts its issues on the delivery board. It reads the runs per
workflow file over all 7 days. What it could not read in full it names under "Not read in
full", and then it does not say that all privileged jobs ran on ARC; when a list of runs
cannot be read at all, it also ends red.

`queue-check.yml` watches the other failure: own runners that stop taking jobs. It is
set to every 4 hours, runs GitHub-hosted, and looks at the private repos. It turns red
and names repo and run when a job waits longer than 1 hour for a runner, or when a job
was cancelled in the last 24 hours after 10 minutes or more without one. A run that a
newer push replaced within those 10 minutes does not count. GitHub often starts
scheduled runs hours late, so the message can come late too.

Policy record:
`governance/registry.yml` exception `public-repo-ci-github-hosted`. The private
repos are unaffected. `CI_FRONTEND_RUNNER_LABELS` does not move a job whose wrapper
sets `frontend-runner-labels`; it does win over `heavy-runner-labels` and
`runner-labels`.
