# Delivery board quickstart

**Board:** <https://github.com/orgs/AutomationNexus/projects/1> — the single
org-wide Project (`AutomationNexus — Delivery`). **Issues are the cards.** A
pull request never gets its own card — open the issue it closes and check its
built-in **Linked pull requests** field to see the PR(s) behind it; the
issue's **Status** is derived from those linked PR(s) automatically. Full
field/automation reference: [`org-project.md`](org-project.md). Live snapshot
from the CLI/agent side: `/board-status` (see below).

## The 3 saved views

| View | Layout | Use it for |
|---|---|---|
| Board — Ongoing work *(default)* | Board, grouped by Status | Day-to-day "what's moving" glance |
| By Repo | Table, grouped by Repository | Per-repo load / cross-repo comparison |
| Release pipeline | Table, filtered to On Dev/Promote Pending/Released, grouped by Repository | What's about to ship, per repo |

## Status pipeline

`Backlog → In Progress → In Review → On Dev → Promote Pending → Released`,
plus `Done` (a closed issue with no versioned release — e.g. a decision, a
docs-only fix, wontfix) and a manual-only `Blocked` state that sits outside
the forward flow.

- **Backlog** — not started, or reopened with no open PR and no linked branch
  (what was merged before does not count for a reopened issue).
- **In Progress** — the issue has an active **linked branch** (via `gh issue
  develop --checkout` or the issue page's "Create a branch" button — a plain
  `git checkout -b` doesn't count) but no PR yet, or its PR is a draft.
- **In Review** — the issue has an open PR that is not a draft.
- **On Dev** — the issue's PR merged to `dev`, not yet released to `main`. With
  several merged PRs: at least one of them is not released yet.
- **Promote Pending** — a dev→main promote PR is open for the issue's repo.
  In practice set by hand: a promote PR names no issue, so the sync cannot link it.
- **Released** — the merge commit of the issue's linked PR (with several, of every
  merged one) is reachable from `main`'s current tip. For StackHull it must be in
  the newest version tag.
- **Done** — the issue is closed and none of its linked PRs reached a
  shippable stage (or it has no linked PR at all) — a completed deliverable
  that isn't a versioned release.
- **Blocked** — set and cleared by hand. The sync leaves it alone while the issue
  is open; a closed issue gets its final status.

**`In Progress → In Review → On Dev → Promote Pending → Released`, and
closed→`Done`, are all automated** — computed from each issue's linked
branch/pull request(s) and, on a merge/PR/intake event, pushed through
near-instantly via a `repository_dispatch` fast path (see
[`org-project.md`](org-project.md)'s "Fast path (repository_dispatch)"
section); the scheduled `org-project-sync.yml` sweep remains the safety net
that catches anything the fast path missed. It is set to every hour, in practice
it runs every 5 to 9 hours. See
[`org-project.md`](org-project.md) for exactly how a linked branch/PR's state
maps to a stage. The card of a closed issue only moves
forward. The card of an open issue can go back to `Backlog`, `In Progress` or
`In Review`, for example when its PR is closed without a merge or the issue is
opened again. A stage set by hand that does not fit is corrected the same way.
After a revert, reopen the issue or open a new one: as long as the old one is not
reopened, its merged PR still counts.

If an issue's Status isn't moving the way you expect, check that its PR is
actually **linked** to it (a closing keyword like `Fixes #123` in the PR
body/description, or a manual link in the issue sidebar) — an unlinked PR is
invisible to the sync no matter how far along it is. Likewise, `In Progress`
only appears once a **linked branch** exists — a plain `git checkout -b`
doesn't create one; use `gh issue develop --checkout` or the issue page's
"Create a branch" button.

## Automated for you vs. set by hand

**Automated:**

- Intake — each repo's `add-to-project.yml` caller adds new **issues** to the
  board on open (PRs are intentionally not added as separate cards).
- New issue defaults to **Backlog** if it has no Status yet.
- The Status pipeline transitions above, derived from linked branches/PRs, on
  a near-instant `repository_dispatch` fast path with the scheduled sweep as the
  safety net.
- **Area/Type** filled from the issue's labels (`bug`→bug,
  `enhancement`→feature, `documentation`→docs, `security`→security,
  `chore`→chore) — only when unset, never overriding a manual value.
- The weekly **"📊 Delivery digest"** tracking issue (Monday mornings).

**Set by hand (humans, in the UI):**

- **Area/Type**, if the issue has none of the labels above.
- **Blocked**, and clearing it again once unblocked.
- Optionally, an **Iteration**/sprint assignment (native GitHub field, not
  required by anything above).

## Triaging a new item (checklist)

1. If the issue has no `bug`/`enhancement`/`documentation`/`security`/`chore`
   label, set **Area/Type** manually.
2. When you open the fixing PR, link it to the issue (a closing keyword, or a
   manual link) so the board can actually see it and derive Status.
3. If work is genuinely blocked, set **Blocked** by hand; clear it yourself
   once it isn't anymore.

## More

- Live delivery-board summary any time: `/board-status` (dispatches
  `org-inspector`, read-only — query only, never writes Project fields).
- Weekly rollup: the **"📊 Delivery digest"** issue in `.github` (Status
  counts including `Done`, in-flight item ages, last-7-days releases, and a
  reconciliation count of any non-issue legacy items still on the board).
- Full field list, automation internals, derived-status table, and
  rollout/credential details: [`org-project.md`](org-project.md).
