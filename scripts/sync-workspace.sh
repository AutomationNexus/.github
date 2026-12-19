#!/usr/bin/env bash
# Sync the canonical workspace-root Claude Code layer (workspace/CLAUDE.md +
# workspace/.claude/) from this repo to the AutomationNexus workspace root -- the
# local directory that contains all the org repo clones. The workspace root is NOT
# a git repository, so this is a local copy, not a push. The canonical source is
# versioned HERE; never hand-edit the root copies (this script overwrites them).
#
# Usage:
#   scripts/sync-workspace.sh --check   # report drift between canonical and root; no changes
#   scripts/sync-workspace.sh           # copy; refuses if existing root copies have drifted
#   scripts/sync-workspace.sh --force   # copy even over drifted root copies (backup taken first)
#
# Where the root is: the nearest ancestor of this clone holding an `.an-workspace-root`
# marker file (the clone lives at <root>/platform/.github in the domain layout, so "my
# parent" is no longer the root); without a marker, the parent of this clone (the parent of
# its domain folder, if it sits in one). Either way the
# root must hold a clone of AutomationNexus/.github (at .github/ or platform/.github/), and a
# domain folder (platform, cognitivesystems, stackhull, apps) or _worktrees/ is never the root:
# a stray marker inside platform/ would otherwise make the platform desk the "root" and let a
# --force run overwrite it. A directory whose parent holds the marker is refused for the same
# reason. The filesystem root, a drive root and the home directory are refused as well, and so is
# a root where a domain folder, a desk's CLAUDE.md/.claude, or any parent of a file this script
# would copy or delete is a symlink or an NTFS junction (in every mode, --check included): a copy
# or a delete through a link would land outside the workspace layer.
#
# What is managed:
#   workspace/CLAUDE.md, workspace/.claude/**  ->  <root>/CLAUDE.md, <root>/.claude/**
#   workspace/domains/<d>/**                   ->  <root>/<d>/**   (a domain desk; only rendered
#                                                  when the folder <root>/<d>/ already exists --
#                                                  otherwise skipped and reported)
# README.md files and workspace/.backups/ are never copied.
#
# Stale files: a file under a managed .claude/ subtree at the destination (agents/, commands/,
# and any other directory the canonical .claude/ ships) that the canonical source no longer
# has -- e.g. an agent that moved down to a domain desk -- is stale. It is reported by --check
# and deleted by a --force run (deleting is destructive, so it needs the same --force as
# overwriting drift). Nothing outside those subtrees is ever deleted: settings.local.json,
# worktrees/, and any other local file in .claude/ are left alone, and so is anything outside
# the managed CLAUDE.md/.claude set.
#
# Before any overwrite or delete, the current root and domain-desk CLAUDE.md/.claude are
# snapshotted to workspace/.backups/<UTC-stamp>/ (gitignored, same layout as the root) --
# nothing is ever lost.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SRC="${REPO_DIR}/workspace"
ROOT_MARKER=".an-workspace-root"
TAB=$'\t'

find_marker_root() { # start dir -> the nearest ancestor holding the marker
  local d="$1" up
  while [ -n "$d" ]; do
    if [ -f "${d}/${ROOT_MARKER}" ]; then printf '%s' "$d"; return 0; fi
    up="$(dirname -- "$d")"
    [ "$up" != "$d" ] || return 1
    d="$up"
  done
  return 1
}
# Start above the clone so a marker inside the repo itself can never make the repo the root.
# Without a marker: the parent of the clone (or, for a clone in a domain folder, that folder's
# parent).
WORKSPACE_ROOT="$(find_marker_root "$(dirname -- "$REPO_DIR")" || true)"
if [ -z "$WORKSPACE_ROOT" ]; then
  WORKSPACE_ROOT="$(cd "${REPO_DIR}/.." && pwd)"
  case "$(basename "$WORKSPACE_ROOT")" in
    platform|cognitivesystems|stackhull|apps) WORKSPACE_ROOT="$(cd "${WORKSPACE_ROOT}/.." && pwd)" ;;
  esac
fi

# A domain folder is never the root (see the header), whichever way it was picked.
root_lc="$(basename -- "$WORKSPACE_ROOT" | tr 'A-Z' 'a-z')"
for n in platform cognitivesystems stackhull apps _worktrees; do
  if [ "$root_lc" = "$n" ]; then
    echo "ERROR: refusing ${WORKSPACE_ROOT} as the workspace root: it is a domain folder" >&2
    echo "       (a stray ${ROOT_MARKER} inside it? the marker belongs in the parent). Refusing to touch anything." >&2
    exit 1
  fi
done
if [ -f "$(dirname -- "$WORKSPACE_ROOT")/${ROOT_MARKER}" ]; then
  echo "ERROR: refusing ${WORKSPACE_ROOT} as the workspace root: its parent holds ${ROOT_MARKER}," >&2
  echo "       so it is a folder inside the real root. Refusing to touch anything." >&2
  exit 1
fi

# Never the filesystem root, a drive root or the home directory (same rule as assert_safe_root
# in clean-workspace.sh): a bad --root-ish layout must not be able to aim a --force run at them.
ws_real="$(cd "$WORKSPACE_ROOT" 2>/dev/null && pwd -P || true)"
home_real="$(cd "${HOME:-/nonexistent}" 2>/dev/null && pwd -P || true)"
if [ -z "$ws_real" ]; then
  echo "ERROR: workspace root not found: ${WORKSPACE_ROOT}. Refusing to touch anything." >&2
  exit 1
fi
if [ "$ws_real" = "/" ] || { [ -n "$home_real" ] && [ "$ws_real" = "$home_real" ]; }; then
  echo "ERROR: refusing to operate on ${ws_real} (filesystem root or home directory). Refusing to touch anything." >&2
  exit 1
fi
case "$ws_real" in
  [A-Za-z]:|/?)
    echo "ERROR: refusing to operate on drive root ${ws_real}. Refusing to touch anything." >&2
    exit 1 ;;
esac

# Sanity: refuse to touch anything unless the root holds a clone of AutomationNexus/.github
# (flat at .github/, or platform/.github/ in the domain layout). Same rule as assert_safe_root
# in clean-workspace.sh, minus the root CLAUDE.md that a first sync creates. Never key this on
# an app repo: app repos get retired.
ws_gh="${WORKSPACE_ROOT}/.github"
for cand in "${WORKSPACE_ROOT}/platform/.github" "${WORKSPACE_ROOT}/.github"; do
  if [ -e "${cand}/.git" ]; then ws_gh="$cand"; break; fi
done
ws_origin="$(git --git-dir="${ws_gh}/.git" remote get-url origin 2>/dev/null || true)"
ws_origin="$(printf '%s' "$ws_origin" | tr '[:upper:]' '[:lower:]' | tr -d '\r' | sed -E 's#^https://[^/@]+@#https://#')"
case "$ws_origin" in
  https://github.com/automationnexus/.github|https://github.com/automationnexus/.github.git|\
  git@github.com:automationnexus/.github|git@github.com:automationnexus/.github.git|\
  ssh://git@github.com/automationnexus/.github|ssh://git@github.com/automationnexus/.github.git) ;;
  *)
    echo "ERROR: ${WORKSPACE_ROOT} does not look like the AutomationNexus workspace root" >&2
    echo "       (no .github/ or platform/.github/ clone of AutomationNexus/.github). Refusing to touch anything." >&2
    exit 1 ;;
esac

MODE="${1:-copy}"
case "$MODE" in
  --check|--force|copy) ;;
  *) echo "usage: $0 [--check|--force]" >&2; exit 2 ;;
esac

# Domain desks: workspace/domains/<d>/ renders to <root>/<d>/, but only into a folder that
# already exists (the folder is created by the layout move, never by this script) and is not
# itself a repo clone.
ACTIVE_DOMAINS=()
SKIPPED_DOMAINS=()
if [ -d "${SRC}/domains" ]; then
  for dd in "${SRC}/domains"/*/; do
    [ -d "$dd" ] || continue
    d="$(basename "${dd%/}")"
    case "$d" in .*|_*|-*|*[!A-Za-z0-9_-]*) continue ;; esac
    if [ -d "${WORKSPACE_ROOT}/${d}" ] && [ ! -e "${WORKSPACE_ROOT}/${d}/.git" ]; then
      ACTIVE_DOMAINS+=("$d")
    else
      SKIPPED_DOMAINS+=("$d")
    fi
  done
fi

# Managed file list, one "<source path under workspace/><TAB><destination path under the root>"
# per line: everything under workspace/ except this repo's own docs/backups, with the domain
# desks mapped to their own folders (and left out entirely when that folder is absent).
managed_pairs() {
  local rel d
  while IFS= read -r rel; do
    printf '%s\t%s\n' "$rel" "$rel"
  done < <( cd "$SRC" && find . -type f \
      ! -name 'README.md' \
      ! -path './.backups/*' \
      ! -path './domains/*' \
      | sed 's|^\./||' | sort )
  if [ "${#ACTIVE_DOMAINS[@]}" -gt 0 ]; then
    for d in "${ACTIVE_DOMAINS[@]}"; do
      while IFS= read -r rel; do
        printf 'domains/%s/%s\t%s/%s\n' "$d" "$rel" "$d" "$rel"
      done < <( cd "${SRC}/domains/${d}" && find . -type f ! -name 'README.md' \
          | sed 's|^\./||' | sort )
    done
  fi
}

MANAGED_DEST_LIST="$(mktemp 2>/dev/null || mktemp -t syncws)"
trap 'rm -f "$MANAGED_DEST_LIST"' EXIT
managed_pairs | cut -f2 > "$MANAGED_DEST_LIST"

# Stale files, one "<destination path under the root><TAB><managed subtree it sits in>" per
# line. The subtrees are <base>/.claude/<sub> for the root and every rendered domain desk,
# where <sub> is agents, commands, and every directory the canonical .claude/ ships.
stale_files() {
  local base canon prefix sub f rel subs s
  local -a bases=("")
  if [ "${#ACTIVE_DOMAINS[@]}" -gt 0 ]; then bases+=("${ACTIVE_DOMAINS[@]}"); fi
  for base in "${bases[@]}"; do
    if [ -z "$base" ]; then canon="${SRC}/.claude"; prefix=""; else canon="${SRC}/domains/${base}/.claude"; prefix="${base}/"; fi
    subs="agents commands"
    if [ -d "$canon" ]; then
      for s in "$canon"/*/; do
        [ -d "$s" ] || continue
        s="$(basename "${s%/}")"
        case " $subs " in *" $s "*) ;; *) subs="${subs} ${s}" ;; esac
      done
    fi
    for sub in $subs; do
      [ -d "${WORKSPACE_ROOT}/${prefix}.claude/${sub}" ] || continue
      while IFS= read -r f; do
        rel="${f#"${WORKSPACE_ROOT}"/}"
        if ! grep -Fxq -- "$rel" "$MANAGED_DEST_LIST"; then
          printf '%s\t%s\n' "$rel" "${prefix}.claude/${sub}"
        fi
      done < <(find "${WORKSPACE_ROOT}/${prefix}.claude/${sub}" -type f ! -name 'README.md' | sort)
    done
  done
}

DRIFTED=()
MISSING=()
STALE=()
STALE_SUB=()
while IFS="$TAB" read -r src_rel dest_rel; do
  [ -n "$src_rel" ] || continue
  dest="${WORKSPACE_ROOT}/${dest_rel}"
  if [ ! -f "$dest" ]; then
    MISSING+=("$dest_rel")
  elif ! diff -q "${SRC}/${src_rel}" "$dest" >/dev/null 2>&1; then
    DRIFTED+=("$dest_rel")
  fi
done < <(managed_pairs)
while IFS="$TAB" read -r rel sub; do
  [ -n "$rel" ] || continue
  STALE+=("$rel")
  STALE_SUB+=("$sub")
done < <(stale_files)

# Symlinks and junctions: a copy or a stale delete that passes through one lands in whatever
# it points at, outside the workspace layer. Refuse (in every mode, --check included) when a
# domain folder, a desk's CLAUDE.md/.claude, or any parent directory or file of a managed or
# stale destination is a link. [ -L ] is also true for an NTFS junction under Git Bash.
LINKED=()
note_link() { if [ -L "$1" ]; then LINKED+=("${1#"${WORKSPACE_ROOT}"/}"); fi; }
walk_up() { # a path below the root -> note_link on it and on every parent below the root
  local p="$1"
  while [ "$p" != "$WORKSPACE_ROOT" ] && [ "$p" != "/" ] && [ -n "$p" ] && [ "$p" != "${p%/*}" ]; do
    note_link "$p"
    p="${p%/*}"
  done
}
for n in platform cognitivesystems stackhull apps; do note_link "${WORKSPACE_ROOT}/${n}"; done
walk_up "${WORKSPACE_ROOT}/.claude"
walk_up "${WORKSPACE_ROOT}/CLAUDE.md"
if [ "${#ACTIVE_DOMAINS[@]}" -gt 0 ]; then
  for d in "${ACTIVE_DOMAINS[@]}"; do
    walk_up "${WORKSPACE_ROOT}/${d}/.claude"
    walk_up "${WORKSPACE_ROOT}/${d}/CLAUDE.md"
  done
fi
while IFS= read -r rel; do
  [ -n "$rel" ] || continue
  walk_up "${WORKSPACE_ROOT}/${rel}"
done < "$MANAGED_DEST_LIST"
if [ "${#STALE[@]}" -gt 0 ]; then
  for rel in "${STALE[@]}"; do walk_up "${WORKSPACE_ROOT}/${rel}"; done
fi
if [ "${#LINKED[@]}" -gt 0 ]; then
  echo "ERROR: these paths under ${WORKSPACE_ROOT} are symlinks or junctions, so a copy or a stale" >&2
  echo "       delete would go through them to somewhere else. Refusing to touch anything:" >&2
  printf '         %s\n' "${LINKED[@]}" | sort -u >&2
  echo "       Replace each with a plain folder (or file) and run this again." >&2
  exit 1
fi

if [ "${#SKIPPED_DOMAINS[@]}" -gt 0 ]; then
  echo "Domain desks not rendered (no plain folder for them at the root yet): ${SKIPPED_DOMAINS[*]}"
fi
if [ "${#DRIFTED[@]}" -gt 0 ]; then
  echo "Drift (root copy differs from canonical workspace/):"
  printf '  %s\n' "${DRIFTED[@]}"
fi
if [ "${#MISSING[@]}" -gt 0 ]; then
  echo "Missing at root (will be created on copy):"
  printf '  %s\n' "${MISSING[@]}"
fi
if [ "${#STALE[@]}" -gt 0 ]; then
  echo "Stale at root (no longer in canonical workspace/; deleted by --force, backup first):"
  printf '  %s\n' "${STALE[@]}"
fi
if [ "${#DRIFTED[@]}" -eq 0 ] && [ "${#MISSING[@]}" -eq 0 ] && [ "${#STALE[@]}" -eq 0 ]; then
  echo "Workspace root is in sync with workspace/."
  exit 0
fi

if [ "$MODE" = "--check" ]; then
  exit 1
fi

if { [ "${#DRIFTED[@]}" -gt 0 ] || [ "${#STALE[@]}" -gt 0 ]; } && [ "$MODE" != "--force" ]; then
  echo "" >&2
  echo "Refusing to overwrite drifted root copies or delete stale ones. If the drift is" >&2
  echo "expected (the canonical workspace/ changed), or the root was hand-edited and you" >&2
  echo "accept losing those edits (a backup is taken first), re-run with --force." >&2
  exit 1
fi

# Snapshot the current copies before any overwrite or delete: the root layer and every
# rendered domain desk, laid out like the root so a restore is a plain copy back.
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_DIR="${SRC}/.backups/${STAMP}"
mkdir -p "$BACKUP_DIR"
backup_layer() { # destination folder, backup folder
  if [ -f "$1/CLAUDE.md" ]; then mkdir -p "$2"; cp "$1/CLAUDE.md" "$2/CLAUDE.md"; fi
  if [ -d "$1/.claude" ]; then
    mkdir -p "$2/.claude"
    cp -r "$1/.claude/." "$2/.claude/"
  fi
}
backup_layer "$WORKSPACE_ROOT" "$BACKUP_DIR"
if [ "${#ACTIVE_DOMAINS[@]}" -gt 0 ]; then
  for d in "${ACTIVE_DOMAINS[@]}"; do
    backup_layer "${WORKSPACE_ROOT}/${d}" "${BACKUP_DIR}/${d}"
  done
fi
echo "Backed up current root copies to workspace/.backups/${STAMP}/"

# Copy canonical -> root.
while IFS="$TAB" read -r src_rel dest_rel; do
  [ -n "$src_rel" ] || continue
  mkdir -p "$(dirname "${WORKSPACE_ROOT}/${dest_rel}")"
  cp "${SRC}/${src_rel}" "${WORKSPACE_ROOT}/${dest_rel}"
done < <(managed_pairs)

# Delete stale files (already backed up above), then any directory they leave empty -- but
# never the managed subtree itself.
i=0
while [ "$i" -lt "${#STALE[@]}" ]; do
  rm -f -- "${WORKSPACE_ROOT}/${STALE[$i]}"
  stop="${WORKSPACE_ROOT}/${STALE_SUB[$i]}"
  parent="$(dirname "${WORKSPACE_ROOT}/${STALE[$i]}")"
  while [ "$parent" != "$stop" ] && rmdir "$parent" 2>/dev/null; do
    parent="$(dirname "$parent")"
  done
  i=$((i + 1))
done

echo "Copied workspace/ -> ${WORKSPACE_ROOT}"
if [ "${#STALE[@]}" -gt 0 ]; then
  echo "Deleted ${#STALE[@]} stale file(s) no longer in workspace/ (copies are in the backup)."
fi
echo ""
echo "Reminder: the canonical source is .github/workspace/ (this repo). Changes to it"
echo "go through feature branch -> PR -> master; never hand-edit the root copies."
exit 0
