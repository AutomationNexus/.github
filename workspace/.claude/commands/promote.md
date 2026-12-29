---
description: CI-gated dev→main promotion runbook for one repo (human-confirmed dispatch).
argument-hint: <repo> [patch|minor|major|none]
---

Dispatch `release-manager` for: $ARGUMENTS

It must: verify the target repo's `dev` CI is green; agree the bump-type with the user
(`patch` default; StackHull always `none`); STOP for explicit confirmation before running
`gh workflow run promote-dev-to-main.yml --repo AutomationNexus/<repo> -f bump-type=…`
(`human-confirmation-required` per `CLAUDE.md`'s "Unified authority and confirmation");
then monitor promote run → promote PR → main CI → release tag, reporting each gate.

Scope guard: MediaRefinery / Uploadarr / Memberarr are pyproject-versioned; StackHull prepares its
version by pull request on `dev`, is promoted with `bump-type=none` and needs a human-pushed
`vX.Y.Z` tag on `main` after the promote to publish via its repo-local `release.yml`; HomeAssistant / MikroTik_Systems /
Proxmox_Systems are version-file-scoped (`VERSION`). Any repo not registered in
`governance/registry.yml` has nothing to promote — refuse with an explanation.
