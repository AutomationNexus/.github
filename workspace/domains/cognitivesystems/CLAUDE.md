# CLAUDE.md — cognitivesystems desk

This is the **cognitivesystems** domain desk: the folder `<workspace-root>/cognitivesystems/`.
A session opened here loads this file, the desk's `.claude/` team, and the org `CLAUDE.md`
above it. Repo sessions opened in a repo below this folder load this file too (`CLAUDE.md`
cascades up; `.claude/` does not), so the contracts below also bind work done inside a twin repo.

> **This file is generated.** Canonical source: `automationnexus/.github`,
> `workspace/domains/cognitivesystems/CLAUDE.md`. Edit there (PR to `master`), then run
> `scripts/sync-workspace.sh`. Hand-edits here are flagged as drift and overwritten (after a
> backup) on the next sync. `.github` is a **public** repo: this file holds generic rules,
> routing and contracts only. Hosts, addresses, ports, VM ids, key names and tunnel details never
> appear here; they live in the private twin repos' `docs/` and are linked below by path.

"CognitiveSystems" here is the infrastructure **brand** and the domain id. It is not a repo name
(the product repo is `StackHull`, in the stackhull domain).

## Scope

The repos in this domain are `domains:` → `cognitivesystems` in `governance/registry.yml` (the
registry is authoritative; this table is a convenience copy). Three are private
digital twins of live systems, `dev`/`main`, version-file-scoped, owning team
`automationnexus-cognitivesystems`; `Topology` is a derived diagram (main-only,
no twin of its own), generated from the twins' accepted `main` and never a
source of facts:

| Repo | Twin of | Private facts live in |
|---|---|---|
| `Proxmox_Systems` | The virtualization host(s), their VMs and the runner pool | `Proxmox_Systems/docs/` |
| `MikroTik_Systems` | The router fleet (hub router plus spokes) | `MikroTik_Systems/docs/access/router-access.md`, `MikroTik_Systems/docs/` |
| `HomeAssistant` | The Home Assistant installation | `HomeAssistant/docs/` |
| `Topology` | Derived network/homelab diagram, generated from the three twins | the twins' `docs/` (the diagram is never canonical) |

Paths above are relative to the clones. In the domain layout they sit directly under this
folder; in the flat transition layout they are siblings of it (`../<Repo>/...`). `Proxmox_Systems`
may not have a local clone yet; its twin scaffolding is created through `/new-repo`.
Read the relevant `docs/` before planning: the desk is deliberately free of the specifics.

## When to open a session here

Rule of thumb: open Claude at the **lowest folder that contains every repo you will touch**.

| You want to… | Open Claude in |
|---|---|
| Change one twin (a router change set, a package, a host config) | that repo's folder: it loads the repo's own team and its guarded-apply operator |
| Plan or sequence a change that crosses twins (a host change, then a router change, then a Home Assistant change) | **here**, `cognitivesystems/` |
| Read-only health, drift and backup sweep across all three twins | **here** (`infra-inspector`) |
| Work that spans domains (a release, an audit, governance, cleanup, a new repo) | the workspace root (org desk) |

## Routing to the repo teams

Desk agents (this folder's `.claude/agents/`, both read-only):

| Agent | Model | Use for |
|---|---|---|
| `infra-lead` | sonnet (high effort) | Plans cross-twin work: ordering, blast radius, rollback, and one handoff brief per twin. Never applies anything. |
| `infra-inspector` | haiku | Read-only sweep of the three twins' drift, backup and health signals through each twin's read-only wrappers and CI reports. |

Each twin has its own team that loads only in a session opened inside that repo: the core four
(`architect`, `qa-gatekeeper`, `reviewer`, `security-auditor`), its own planner/engineer/auditor/
inspector agents, and **one operator (`rollout-operator` or the HA release operator) that owns the
guarded apply for that twin**. Every apply, in every case, goes back to that repo's operator. The
desk never runs one and never delegates around one.

## Handoffs and handbacks

Same packets as the org tier; the full field lists are in the org `CLAUDE.md` ("Handoff packet",
"Handback packet", "Agent result envelope"). For a twin repo a handoff additionally states:

- the **target twin and device/host** the change is scoped to, and the single repo operator who
  will apply it (one device at a time);
- the ordering position in the cross-twin sequence and what must be verified before the next step;
- the replacement or return path (see "No-detachment rule") and how long it is held;
- the revert that is armed before the write, and the rollback if it fires;
- links to the private docs the repo session must read, by relative path, never by pasted content.

A handoff is text returned to the invoking session. Do not commit agent-to-agent status reports,
progress logs or coordination files to any repo.

## Collision protocol (reminder)

Full protocol: org `CLAUDE.md`. Before any multi-repo or multi-agent action, and again right
before any push, PR operation, dispatch or merge:

1. `git status --short --branch`, `gh pr list` and `gh run list` for every twin touched.
2. Another session's feature branch, an open PR on the same files, or a running workflow counts as
   active work. Twin repos are often under change by a repo session at the same time as the desk.
3. Never `reset --hard`, `clean` or force-checkout over a branch you did not create this turn.
4. Isolate in a worktree (`<root>/_worktrees/<repo>-<purpose>`, or `../<repo>-<purpose>` in the flat
   layout) off the repo's `origin/dev`.
5. Re-check live state right before every mutating call; if it moved, report the race instead of
   continuing from a stale plan.

## The desk is read-only

- **No raw `ssh` or `scp`.** They are under `ask` in this desk's `.claude/settings.json` so a
  prompt appears if anyone tries, but desk agents do not use them, and never open a login with
  any key. A raw shell on a live system is a repo-operator decision made by the human.
- **Inspect only through each twin's read-only wrappers** (the tools its `CLAUDE.md` "Tools" table
  marks as not writing) and through the twins' CI reports (`gh run list`, the issues the report-only
  monitors open). If a wrapper's description says it also writes (to the device, or to the working
  tree), the desk does not run it.
- **Never run an apply path**: `guarded-apply`, `deploy-to-haos`, `push-dashboard` and their
  equivalents are denied in this desk's settings. Every apply goes back to the owning repo's
  operator, run locally by the human with that repo's confirmation.
- **Do not edit twin content from the desk** (inventory, desired state, change scripts, configs,
  host snapshots). Those files are the inputs to an apply and belong to the repo session and its
  QA gate. The "small mechanical cross-repo edits" allowance of the org desk does not extend to
  this domain's apply inputs.
- Never read key material or anything under the credentials folder (denied in settings), never
  decrypt a backup, never print a secret.

## Domain contracts

### Live is canonical (the twin contract)

For every twin the **live system is canonical**; Git holds the accepted twin. The human
pull/review/PR path is the only route from live data into Git. A merge, promote, tag or CI alert
never writes to a router or host and never pulls live data. CI is report-only: it opens issues,
it never commits, branches, applies or backs up. `main` and `vX.Y.Z` mark the last promoted
baseline; a tag is a checkpoint, not a deployment. Each twin has **exactly one writer**: a
local, human-confirmed guarded apply with its own key.

### Guarded apply

- **Confirm each target.** One explicit human confirmation names the apply, the repo, the single
  device/host/entity target and the exact script (committed and equal to `HEAD`). A confirmation
  for one target is never reused for another.
- **Revert armed before the write.** The apply takes its own snapshot first and arms an automatic
  revert on the target before it changes anything. Only a provably write-free failure disarms it;
  any other failure leaves it armed to fire.
- **Never retry a failed apply.** Read the one-line result, inspect read-only, and hand the
  situation back to the human and the repo operator. A retry is a new, separately confirmed apply.
- **One device at a time.** No fan-out, no batching of targets across devices or twins in one run.
- Each twin documents its own runbook (for the router twin, `docs/runbooks/guarded-apply.md` in
  `MikroTik_Systems`; for the others, the equivalent under their `docs/`). The runbook wins on
  mechanics; this section wins on authority.

### No-detachment rule

Never lock out, detach or orphan any device in the fleet.

- Build and **prove the replacement path first**, from the side that will use it, and **hold it
  for 10 minutes** before anything depends on it. Move clients only with the device in hand.
- The **old path is removed last**, after the replacement has been proven and held.
- The **Proxmox console of the host is the emergency path**: any change to a path to the hub
  router or the host itself must leave that console route intact and tested.
- If you cannot show a working return path, the change does not go ahead. Raise it to the human.

### Cross-twin ordering

The three twins are coupled; a change in one can cut management of the others.

1. **Proxmox host first**, then **MikroTik**, then **Home Assistant**. A change that needs more
   than one is sequenced in that order, each step applied and verified by its own repo's operator
   before the next step is even briefed for apply.
2. **The hub router is a VM on a Proxmox host**, so a host change (network, bridges, firewall,
   VM or storage) can cut management of the whole router fleet. Treat every host change as a
   fleet-wide risk and read `Proxmox_Systems/docs/` and
   `MikroTik_Systems/docs/access/router-access.md` before planning.
3. **Re-read the host's firewall rules before any host change**, live and from the twin's latest
   snapshot, and list which forwards, hairpin and bridge rules other twins and sites depend on.
   A rule that looks unused is only unused once the twin docs say nothing relies on it.
4. Home Assistant reads some services that run on VMs of the same host, so a host or router change
   can break its integrations; plan its check as the last step, not as an afterthought.
5. Keys are per system: a read-only key for inspection and CI monitors, a separate operator key used
   only by that twin's guarded apply, kept outside git. No key may reach every system, and a key is
   retired only after its replacement is proven and held (the no-detachment rule applies to keys).
   Rotating or moving keys is a live change, run per system from that twin's repo session.

### Where the private facts are

`Proxmox_Systems/docs/`, `MikroTik_Systems/docs/access/router-access.md` and
`HomeAssistant/docs/` hold the topology, access paths, runbooks and plans. They are private and
are the source of truth for hosts, addresses and procedure; do not copy their specifics into this
desk, a handoff that leaves the private repos, a PR body in a public repo, or an issue.
