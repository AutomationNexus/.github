---
description: Guided new-repo creation from a starter bundle (scaffold and bootstrap wiring included).
argument-hint: <repo-name> [group A-E]
---

Walk the user through creating a new org repo: $ARGUMENTS

1. Read `.github/docs/new-repo-guide.md` and confirm the group (A python-docker /
   B python-pypi / C docker-ha-addon / D infra-main-only / E ha-config), the repo name,
   and public vs private.
2. Recap what will happen: an **empty** repo (`gh repo create AutomationNexus/<name>
   --private|--public`), then `scripts/bootstrap-repo.sh <owner/repo> <group>
   <public|private>`, which scaffolds the group's starter bundle from `templates/`
   (`scripts/compose-template.sh`; there are no live `template-*` repos any more) as the
   first commit on `main`, then sets CI-Bot App secrets (group B also needs
   `PYPI_API_TOKEN` in the operator's env), creates `dev` for the main-dev groups, sets
   the default branch, and applies rulesets for public repos. Placeholders are replaced
   afterwards per the guide.
3. STOP for explicit human confirmation before any `gh repo create`, secret write, or
   push — this is an `admin-state` action under `CLAUDE.md`'s "Unified authority and
   confirmation".
4. After bootstrap, run the guide's verification commands and report the results.
