---
description: CI-gated dev→main promotion runbook for one repo (human-confirmed dispatch).
argument-hint: <repo> [patch|minor|major]
---

Dispatch `release-manager` for: $ARGUMENTS

It must: verify the target repo's `dev` CI is green; agree the bump-type with the user
(`patch` default); STOP for explicit confirmation before running
`gh workflow run promote-dev-to-main.yml --repo AutomationNexus/<repo> -f bump-type=…`
(`human-confirmation-required` per `CLAUDE.md`'s "Unified authority and confirmation");
then monitor promote run → promote PR → main CI → release tag, reporting each gate.

Scope guard: MediaRefinery / Uploadarr / Memberarr are pyproject-versioned;
HomeAssistant / MikroTik_Systems / Proxmox_Systems are version-file-scoped (`VERSION`).
StackHull is main-only (no `dev`, no promote workflow — its releases are a `chore/release-*`
PR plus a human-pushed tag) and the `template-*` repositories have no promote workflow —
refuse both with an explanation.
