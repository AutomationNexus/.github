# workspace/ — canonical org-tier Claude Code layer

This directory is the versioned source of truth for the AutomationNexus **workspace
root**'s Claude Code layer:

- `CLAUDE.md` → copied to `<workspace-root>/CLAUDE.md`
- `.claude/` (org agents, org commands, settings) → copied to `<workspace-root>/.claude/`

The workspace root (the local directory containing all the org repo clones) is **not a
git repository**, so it cannot version these files itself — they are versioned here and
copied into place by `scripts/sync-workspace.sh`.

## Rules

- **Never hand-edit the root copies.** Edit here, land the change via feature branch →
  PR → `master`, then run `scripts/sync-workspace.sh` (or `/sync-workspace` from a
  platform-desk Claude Code session).
- The sync script refuses to overwrite drifted root copies without `--force`, and always
  snapshots the previous root copies to `workspace/.backups/<UTC-stamp>/` (gitignored)
  before overwriting — nothing is ever lost.
- A file removed from this directory is **stale** at the root: the script reports it
  (`--check` exits 1) and deletes it on a `--force` run, after the backup above. Only files
  under the managed `.claude/` subtrees (`agents/`, `commands/`, and any other directory
  this layer ships) are ever deleted; `settings.local.json`, `worktrees/` and anything
  outside the managed set are never touched.
- The root is found by its `.an-workspace-root` marker file (searched upward from the
  clone, so the clone may live at `platform/.github` or in `_worktrees/`), falling back to
  the clone's parent for the flat layout. A domain folder (`platform`, `cognitivesystems`,
  `apps`) or `_worktrees/` is never accepted as the root, and neither is a
  directory whose parent holds the marker (so a stray marker inside `platform/` cannot make
  the platform desk the root). The filesystem root, a drive root and the home directory are
  refused too, and so is a root where a domain folder, a desk's `CLAUDE.md`/`.claude`, or a
  parent of any managed file is a symlink or an NTFS junction (a copy or delete through it
  would land outside the layer). A `domains/<d>/` subtree here renders to
  `<root>/<d>/` only when that folder already exists at the root; it is never copied to the
  root itself.

## What lives here

- `.claude/agents/` — the 4 org-tier agents (chief-architect, release-manager,
  security-officer, org-inspector). These load ONLY in sessions opened at the workspace
  root — `.claude/` does not cascade from parent directories the way `CLAUDE.md` does.
- `.claude/commands/` — the 6 org commands (`/org-status`, `/board-status`, `/dispatch`,
  `/promote`, `/org-audit`, `/new-repo`).
- `domains/<id>/` — the three domain desks (a `CLAUDE.md` plus a `.claude/` with desk
  agents and commands), rendered to `<root>/<id>/` when that folder exists. The
  `.github`-internals roles live on the **platform desk**:
  `domains/platform/.claude/agents/` (platform-engineer) and
  `domains/platform/.claude/commands/` (`/sync-workspace`, `/clean-workspace`). They load only in a session opened at `platform/`, never at the
  org desk. Desk agents and commands are registered under `domains:` → `desk_agents:` /
  `desk_commands:` in `governance/registry.yml`.
- `.claude/settings.json` — deny-only permission list for root sessions (superset of the
  `templates/_shared` baseline, since a root session can see every clone's secrets).

The org model (org tier ↔ domain tier ↔ repo tier) is documented in this directory's
`CLAUDE.md` under "Agent organization"; the full operating protocol and the handoff and
handback packets are in `.claude/commands/dispatch.md`. `CLAUDE.md` is loaded into every
session of every repo, so keep it short: a rule every session needs goes there, a procedure
goes into the command or agent file that runs it.
