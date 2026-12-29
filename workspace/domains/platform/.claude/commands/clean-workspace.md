---
description: Reclaim the workspace base (clones + _worktrees + .claude + CLAUDE.md) through scan, per-repo consult, exact-list confirmation, apply, and verify.
argument-hint: "[--check]"
---

Run this from a session opened at the **platform desk** (`platform/`, where this command
loads; Git Bash), using `scripts/clean-workspace.sh` from the `.github` clone
(`platform/.github`). It is `human-confirmation-required`: nothing is removed without an
explicit human yes naming the exact item list. The operation is local-only — it never
pushes, never touches a protected trunk, never deletes uncommitted work, and never removes
a repo clone, `.claude/`, or `CLAUDE.md`. The target end state of the workspace base is
exactly: **repo clones (in domain folders) + `_worktrees/` + `.claude/` + `CLAUDE.md`**. Pending work survives as a pushed
branch inside its clone, never as a loose worktree or scratch directory.

Steps, always in this order:

1. **Preconditions** — platform-desk session, Git Bash, no multi-agent sweep in flight.
   Pass `--root <workspace-root>` if the script cannot find the root from the clone.
   Every temporary file (scan, decisions, apply report) goes under `mktemp -d` — never
   inside the workspace base.
2. **Scan** — `bash platform/.github/scripts/clean-workspace.sh --check --format tsv --report
   "$TMP/scan.tsv"` (add `--root <workspace-root>` when not run from it). Show the table
   and the `@@PLAN` marker line. If nothing is removable and `--verify` is clean, report
   "workspace clean" and stop.
3. **Group** — group the `@@ITEM` rows by `repo` / `suggested_repo`. Protected, active and
   outside-root items are report-only and never enter the removal list. After the marker a
   row has 21 tab-separated fields: item id, kind, repo, suggested repo, path, state,
   action, branch, tip, age, on remote, PR state, PR number, dirty, ignored files,
   sensitive, size, mtime, fingerprint (19), note, ignored secret files (21).
4. **Consult** — spawn one read-only `Explore` agent per repo with leftovers, at most 4 in
   flight. Each agent must:
   - read `<repo>/CLAUDE.md` and `<repo>/.claude/agents/*.md` to learn that repo's own
     policy for its branches, worktrees, and scratch state;
   - verify live state with read-only commands only (`git status`, `git log`,
     `git branch -r --contains`, `git merge-base`, `gh pr list`, `gh pr view`);
   - for orphan directories, inspect contents, size, mtime, whether a `.git` exists, and
     whether sibling repos' docs reference them;
   - **never** write, checkout/reset/clean, mutate branches or worktrees, run a mutating
     `gh` call, or push.

   Return one line per item — `ITEM <id> class=<merged|active|pending|stale|orphan|keep-dirty|keep-unknown>
   evidence="…" recommended=<remove|keep> confidence=<high|medium|low>` — plus the standard
   agent result envelope. Doubt resolves to `keep`.
5. **Consolidate** — build one table: # | Item ID | Repo | Kind | Target | Class | Ignored
   secret files | Evidence | Recommended | Consequence. "Ignored secret files" is field 21 of
   the row: file names only, "none" when it is empty. For a folder without git it names every
   file that looks like a secret. Never open one of these files or show
   what is in it. Unclassified or conflicting items are `keep`. Items that
   are dirty, active, locked, diverged, or whose GitHub state is unavailable go under
   "Kept — needs human", never into the removal list.
6. **Confirm the exact list** — show every removal together with its consequence
   ("worktree removed, branch retained for its open PR", "worktree + branch deleted, SHA
   recoverable from the apply report", "orphan directory permanently deleted,
   unrecoverable"). Name every item with ignored secret files one by one, with the file names:
   git does not count them as changes, and they are deleted for good with the item. Get
   one explicit yes; the human may deselect IDs. Then write the
   decisions file under `$TMP`:

   ```
   # clean-workspace-decisions v1
   # scan_id: <scan_id from the @@CLEANWS header>
   # approved_by: <human>
   # approved_at: <UTC ISO-8601 now>
   # item_id<TAB>decision<TAB>fingerprint<TAB>note
   od:design-mocks	remove	<fingerprint>	scratch dir; no .git
   ```

   The columns are separated by tabs. The fingerprint is field 19 of the item's `@@ITEM` row
   in the approved scan, copied as it is; a row without one is refused.
   Copy the ID as it is too: when two worktrees of one clone have the same folder name, it holds
   the path (`wt:<repo>:_worktrees/<name>`). An ID that occurs twice is refused.

   Exit 3 means the decisions file was refused as a whole and nothing was removed: the scan is
   too old, a header line is missing, or a row has an unknown, protected or repeated ID or no
   fingerprint. The error names the reason. Go back to step 2; never edit the file until it passes.

   The scan is slow on a large workspace: 39 to 44 minutes for 133 worktrees and 140 branches
   on a Windows PC in use. The age of the scan counts from its start, and `--apply` scans everything again
   before it checks the age. When the scan of step 2 took longer than about 10 minutes, the normal
   limit of 30 minutes is too short, so add `--scan-max-age-min 90` to the command of step 7. Two
   scans and the approval have to fit into that time; at 40 minutes a scan that leaves about 10
   minutes for steps 3 to 6, so remove leftovers before there are that many. The longer limit only allows an older scan:
   every item is still compared with its approved fingerprint. Do not use it for a scan of an
   earlier session, or to get past another refusal.

7. **Apply** — `bash platform/.github/scripts/clean-workspace.sh --apply --decisions
   "$TMP/decisions.tsv" --report "$TMP/apply.tsv"`. It re-validates freshness and per-item
   fingerprints before removing anything. Exit 4 means the state changed since
   the scan: discard the decisions file and restart at step 2. Exit 5 means an action was
   refused or failed: report the exact failures and stop — never retry with force and
   never edit the decisions file to route around a refusal.
8. **Verify + report** — run `--verify`, then `--check`. Report the final base inventory,
   any extras, and every kept item. Kept dirty work is never removed: list path, branch,
   a `git status` summary, and the human's options (normal PR, stash, explicit abandon).
   This command never stashes, resets, cleans, or discards.
   A worktree whose folder was deleted by hand stays registered in its clone, and its branch
   stays too; when the folder is really gone and was not just moved, a person can clear the entry
   with `git -C <clone> worktree remove <old path>`, and the next scan can then judge the branch.

Why this exists: the harness auto-removes an isolation worktree only when it is unchanged,
so any worktree that did real work leaks after its PR merges; sibling worktrees, artifact
and session-scratch directories, and dead worktree remnants accumulate the same way, and a
clone can be left parked on an outdated branch. Stale local state is a collision-protocol
hazard — another session can misread it as active work — so run this after multi-agent
sweeps. Each repo's own `CLAUDE.md`/agents decide what in that repo is stale (one consult
per repo), and only an exact human-approved list is ever removed. `/org-status` surfaces
the same leftovers read-only; apart from a session removing the worktree it made itself,
`/clean-workspace` is the only path that removes them.

The legacy `--prune` (merged-only) path still works; it is also human-confirmed.
