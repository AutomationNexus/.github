# Rulesets (public repos only)

GitHub Free does not support rulesets/branch protection on **private** repos —
those rely on the CI guards + `auto-revert: true` instead.

`actor_id: 4168350` is the **AutomationNexus CI Bot** App (bypass actor) so promote/
auto-merge can push. If the App ID ever changes, update both JSON files.

Apply to a public repo:
```
gh api repos/AutomationNexus/<repo>/rulesets -X POST --input protect-main.json
gh api repos/AutomationNexus/<repo>/rulesets -X POST --input protect-dev.json   # skip for main-only repos
```

Required checks are the universally-present ones (`ci / quick-checks`,
`semgrep / Semgrep`) so a skipped optional job never blocks merges.

`ci / quick-checks` merged the old `ci / hygiene`, `ci / lint` and
`ci / test-standards` jobs on 2026-12-01 (one pod instead of three);
`ci / guards` merged the five `ci / Guard …` jobs at the same time. A ruleset
that still lists an old context never sees it reported and blocks every PR —
when a job that is a required check is renamed, update `protect-*.json` and
every live ruleset in the same window as the `v1` move.

## What the rulesets do not stop

`protect-dev.json` and `protect-main.json` name the CI-Bot App as the only bypass actor, with
`bypass_mode: always`: this is what lets auto-merge and promote work. `protect-master.json` names
nobody, because no workflow needs a bypass in this repo. All three require **no approval**
(`required_approving_review_count: 0`). They stop a direct push, a force-push, a branch deletion
and a merge with red checks by everyone who is not on the bypass list. They do not make sure that
a human looked at a change: whoever has write access can merge their own PR once the checks are
green, and on `dev` and `main` the CI-Bot may bypass every rule.

So "a human merges" stays a working rule for `master` too, not a technical lock. Whether an
approval becomes required there is open for the owner to decide.

GitHub keeps its own copy of a ruleset and does not read these files. After a change here, change
the live ruleset too, and read the live one before you rely on it.

## `.github` itself (`protect-master.json`)

`.github`'s own trunk is `master` (no dev/main split — see the repo's `CLAUDE.md`). Apply:
```
gh api repos/AutomationNexus/.github/rulesets -X POST --input protect-master.json
```

`.github`'s workflow files under `.github/workflows/` (`ci.yml`, `semgrep.yml`, etc.) are
`workflow_call`-only reusable-workflow *definitions* for consumer repos — `.github` never
triggered them on itself, so before this ruleset existed its own PRs reported zero status
checks. `self-ci.yml` and `self-semgrep.yml` are the thin caller wrappers that give
`.github` the same `ci / quick-checks`, `semgrep / Semgrep` checks every consumer
repo already has (the standard `main-only` CI pattern). `ci / test` is required here
too: it runs the tests of the shared workflows, scripts and templates. They are named `self-*` only
because `ci.yml`/`semgrep.yml` are already taken by the reusable-workflow source files in
this same directory. Without them, `required_status_checks` in `protect-master.json` would
require checks that never report and permanently block every PR into `master`.
