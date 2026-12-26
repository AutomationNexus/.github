#!/usr/bin/env bash
# Reclaim the AutomationNexus workspace base: leave only repo clones + .claude/ + CLAUDE.md.
#
# The workspace root is NOT a git repository. It holds clones of every org repo -- flat
# siblings (the legacy layout) or grouped under the domain folders (<root>/<domain>/<repo>,
# the target layout; both are discovered while repos are moved one at a time) -- and over
# time they leak local state: harness worktree-isolation sandboxes (auto-removed
# only when unchanged, so any that did real work leak forever), manually-created sibling
# worktrees, merged-and-remote-deleted local branches, checkouts parked on an already-merged
# branch, and ad-hoc scratch/artifact directories beside the clones. Stale local state is a
# collision-protocol hazard: another session can misread it as active work.
#
# The tool is deliberately split into stages so destruction never guesses intent:
#
#   scan    (--check / --scan)  read-only inventory + classification + plan
#   consult                     the orchestrating session asks each repo's agents to
#                               classify the scanned items (see
#                               .claude/commands/clean-workspace.md)
#   approve                     a human confirms the exact removal list; the session writes
#                               a decisions file naming each item ID
#   apply   (--apply)           re-scans and removes ONLY the approved IDs, after
#                               re-validating every safety predicate
#   verify  (--verify)          asserts the base holds only clones + .claude + CLAUDE.md
#
# Safety invariants (apply to every mode):
#   * local-only: never pushes, never touches a protected trunk;
#   * clones, .claude/, CLAUDE.md, CLAUDE.local.md, the root marker file, the domain
#     folders and _worktrees/ are never removable;
#   * uncommitted work is never removed (dirty trees are kept and reported);
#   * a worktree that a session may be working in is never removed: a git lock file, or an entry
#     in its logs/HEAD younger than 24 hours. What cannot be read counts as in use;
#   * a worktree that holds a link to a folder is never removed: `git worktree remove` can go
#     through a junction and empty the folder behind it. The link is named, never removed here;
#   * nothing outside the workspace root is ever touched;
#   * the only thing that authorises a non-merged removal is a decisions file whose
#     header carries scan_id / approved_by / approved_at and whose remove rows carry the
#     item fingerprint from the approved scan.
#
# A leftover is "provably merged" (auto-removable by legacy --prune) when EITHER:
#   * its tip commit is an ancestor of origin/dev, origin/main, or origin/master
#     (catches fast-forward / rebase merges), OR
#   * `gh` reports a MERGED PR whose head commit is that exact tip (catches squash
#     merges, where the pre-squash commits are NOT ancestors of the base).
# Anything else is kept, or removable only through an approved decisions file.
#
# Usage:
#   scripts/clean-workspace.sh                        # --check: read-only scan + plan
#   scripts/clean-workspace.sh --check                # same
#   scripts/clean-workspace.sh --scan --format tsv    # machine-readable markers only
#   scripts/clean-workspace.sh --template FILE        # keep-all decisions template
#   scripts/clean-workspace.sh --apply --decisions FILE [--dry-run]
#   scripts/clean-workspace.sh --verify               # base inventory check
#   scripts/clean-workspace.sh --prune                # LEGACY: remove provably-merged only
#
# Options: --root DIR  --org NAME  --report FILE  --format table|tsv
#          --no-fetch  --no-gh  --gh-bin PATH  --active-days N
#          --scan-max-age-min N  --trash-dir DIR
#
# Workspace layout (every path below is relative to the root):
#   <repo>/                       flat clone                       (legacy, still accepted)
#   <domain>/<repo>/              clone grouped by domain          (target)
#   <domain>/CLAUDE.md, .claude/  the domain desk's layer          (expected, never removable)
#   _worktrees/<repo>-<purpose>/  the one place a worktree belongs (classified like any worktree)
#   .an-workspace-root            marker file: how scripts find the root from any clone
# <domain> is one of platform, cognitivesystems, apps. Anything else sitting in
# the root, in a domain folder or in _worktrees/ is a leftover and is reported as an orphan --
# unless it contains a git repository at ANY depth (a clone or worktree: a .git file or
# directory; or a bare repository: HEAD + objects/ + refs/): a typo'd or differently-cased domain
# folder, apps/<group>/<clone>, _worktrees/<dir>/<worktree>, backup/a/b/c/<clone>, mirror.git.
# That is real work, so it is reported as protected/keep and can never be approved for removal.
# The same rule guards every removal: a worktree, a stray .claude/worktrees/ remnant or an orphan
# is never removed (by --apply or --prune) while another checkout, a bare repository or a
# registered worktree of any scanned repo sits inside it -- git ignores ignored content (an
# ignored .claude/worktrees/<x>) when it decides a worktree is clean, so it would be deleted too.
# A symlink or NTFS junction is never a leftover to remove: an entry under <repo>/.claude/worktrees/
# that is a link, or a <repo>/.claude or <repo>/.claude/worktrees that is one, is reported as
# orphan-link/keep (its contents are not scanned) -- resolving it would point the removal at the
# link's TARGET -- and --apply refuses any stray whose path is a link or is not a direct child of
# the repo's .claude/worktrees/. --prune and --apply re-check a worktree right before removing it (dirty
# now, in use now, or at another commit: kept; forced only for pure line-ending noise), and delete a
# branch only while it still points at the commit of the scan. --prune leaves a worktree with ignored
# sensitive files (.env, keys) to --apply, where a human approves it.
# `git worktree prune` is never run: the git data of a worktree moved by hand is all that still
# points at a commit made there on no branch.
# A check that fails (git, find, awk, grep) never counts as "nothing found": the item is kept or refused.
#
# Exit codes: 0 clean/success, 1 verify found extras, 2 usage,
#             3 decisions invalid/missing approval, 4 state changed since the scan,
#             5 one or more actions failed or were refused.
#
# gh is optional: without it (or unauthenticated/rate-limited) squash-merged branches that
# aren't ancestors of a base can't be confirmed merged, so they are conservatively KEPT --
# the script never guesses a branch is merged.
set -euo pipefail
# An inherited GIT_DIR/GIT_WORK_TREE would silently redirect every `git -C "$repo"` below.
unset GIT_DIR GIT_WORK_TREE GIT_COMMON_DIR GIT_INDEX_FILE
# The .github clone is a dot-directory; without dotglob the `*/` sweep below would
# silently skip it (and any other dot-named clone). nullglob avoids a literal `*/`.
shopt -s dotglob nullglob

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
ORG="AutomationNexus"

# Expected workspace structure. Keep DOMAIN_DIRS in step with the domains of the org layout
# (platform, cognitivesystems, apps); a registry-driven list can replace it later.
ROOT_MARKER=".an-workspace-root"
WORKTREES_DIR="_worktrees"
DOMAIN_DIRS=(platform cognitivesystems apps)

# Root detection: the marker file wins -- the .github clone no longer has to be a direct child
# of the root (it lives at platform/.github in the domain layout, and a worktree of it lives
# under _worktrees/). The search starts above the clone, so a marker file inside the repo can
# never make the repo itself the root. Without a marker, fall back to the parent of this clone
# (or, for a clone sitting in a domain folder, the parent of that folder).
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
ROOT="$(find_marker_root "$(dirname -- "$REPO_DIR")" || true)"
if [ -z "$ROOT" ]; then
  ROOT="$(cd "${REPO_DIR}/.." && pwd)"
  for _d in "${DOMAIN_DIRS[@]}"; do
    if [ "$(basename "$ROOT")" = "$_d" ]; then ROOT="$(cd "${ROOT}/.." && pwd)"; break; fi
  done
fi
MODE="check"
DECISIONS=""
REPORT=""
FORMAT="table"
DO_FETCH=1
NO_GH=0
GH_BIN="gh"
ACTIVE_DAYS=7
SCAN_MAX_AGE_MIN=30
TRASH_DIR=""
DRY_RUN=0
TEMPLATE_OUT=""

TAB=$'\t'
US=$'\037'   # unit separator: non-whitespace, so `read` preserves empty fields

usage() {
  sed -n 's/^# \{0,1\}//p' <<'USAGE_EOF'
# Usage:
#   clean-workspace.sh [--check|--scan] [options]
#   clean-workspace.sh --template FILE [options]
#   clean-workspace.sh --apply --decisions FILE [--dry-run] [options]
#   clean-workspace.sh --verify [options]
#   clean-workspace.sh --prune [options]      (legacy: provably-merged removals only)
#
# Options:
#   --root DIR              workspace root (default: the nearest ancestor of this clone holding
#                           .an-workspace-root, else the parent of this clone)
#   --org NAME              GitHub org (default: AutomationNexus)
#   --report FILE           also write the machine-readable marker stream to FILE
#   --format table|tsv      stdout: human table + markers, or markers only
#   --no-fetch              skip `git fetch origin`
#   --no-gh                 never call gh; classify conservatively
#   --gh-bin PATH           gh executable (default: gh)
#   --active-days N         recent-commit active window (default: 7)
#   --scan-max-age-min N    refuse --apply if the approved scan is older (default: 30)
#   --trash-dir DIR         move removed orphans there instead of deleting them
#   --dry-run               with --apply: validate and print the plan, change nothing
USAGE_EOF
  exit 2
}

die() { printf 'ERROR: %s\n' "$*" >&2; exit 2; }
log() { printf '%s\n' "$*"; }
note() { printf '    %s\n' "$*"; }

# ---------- arguments ----------
while [ "$#" -gt 0 ]; do
  case "$1" in
    --check|--scan) MODE="check" ;;
    --prune) MODE="prune" ;;
    --apply) MODE="apply" ;;
    --verify) MODE="verify" ;;
    --template) [ "$#" -ge 2 ] || usage; MODE="template"; TEMPLATE_OUT="$2"; shift ;;
    --decisions) [ "$#" -ge 2 ] || usage; DECISIONS="$2"; shift ;;
    --root) [ "$#" -ge 2 ] || usage; ROOT="$2"; shift ;;
    --org) [ "$#" -ge 2 ] || usage; ORG="$2"; shift ;;
    --report) [ "$#" -ge 2 ] || usage; REPORT="$2"; shift ;;
    --format) [ "$#" -ge 2 ] || usage; FORMAT="$2"; shift ;;
    --gh-bin) [ "$#" -ge 2 ] || usage; GH_BIN="$2"; shift ;;
    --active-days) [ "$#" -ge 2 ] || usage; ACTIVE_DAYS="$2"; shift ;;
    --scan-max-age-min) [ "$#" -ge 2 ] || usage; SCAN_MAX_AGE_MIN="$2"; shift ;;
    --trash-dir) [ "$#" -ge 2 ] || usage; TRASH_DIR="$2"; shift ;;
    --no-fetch) DO_FETCH=0 ;;
    --no-gh) NO_GH=1 ;;
    --dry-run) DRY_RUN=1 ;;
    -h|--help) usage ;;
    *) printf 'ERROR: unknown argument: %s\n' "$1" >&2; usage ;;
  esac
  shift
done

case "$FORMAT" in table|tsv) ;; *) die "--format must be table or tsv" ;; esac
case "$ACTIVE_DAYS" in ''|*[!0-9]*) die "--active-days must be a number" ;; esac
case "$SCAN_MAX_AGE_MIN" in ''|*[!0-9]*) die "--scan-max-age-min must be a number" ;; esac
if [ "$MODE" = "apply" ]; then
  [ -n "$DECISIONS" ] || die "--apply requires --decisions FILE"
  [ -f "$DECISIONS" ] || die "decisions file not found: $DECISIONS"
fi
# --prune has no dry run: without this, "--prune --dry-run" would remove for real.
if [ "$DRY_RUN" -eq 1 ] && [ "$MODE" != "apply" ]; then
  die "--dry-run works only with --apply; run --check to see what is there"
fi
[ -n "$REPORT" ] && : > "$REPORT"

# ---------- root safety ----------
assert_safe_root() {
  ROOT="$(cd "$ROOT" 2>/dev/null && pwd -P)" || die "workspace root not found"
  [ "$ROOT" != "/" ] && [ "$ROOT" != "$HOME" ] || die "refusing to operate on $ROOT"
  case "$ROOT" in [A-Za-z]:|/?) die "refusing to operate on drive root: $ROOT" ;; esac
  # A domain folder (or _worktrees/) is never the root, even if a stray marker file or an
  # explicit --root points at it: it holds a desk and clones, and the identity check below
  # would otherwise pass for platform/ (it holds .github + its desk's CLAUDE.md). A directory
  # whose parent holds the marker is by definition a folder inside the root, not the root.
  local root_lc; root_lc="$(basename -- "$ROOT" | tr 'A-Z' 'a-z')"
  local _n
  for _n in "${DOMAIN_DIRS[@]}" "$WORKTREES_DIR"; do
    [ "$root_lc" != "$_n" ] || die "refusing ${ROOT} as the workspace root: it is a domain folder (a stray ${ROOT_MARKER} inside it? the marker belongs in the parent)"
  done
  [ ! -f "$(dirname -- "$ROOT")/${ROOT_MARKER}" ] || die "refusing ${ROOT} as the workspace root: its parent holds ${ROOT_MARKER}, so it is a folder inside the real root"
  # Identity check: the workspace root is the directory holding a clone of the org's
  # `.github` repo (flat at <root>/.github, or <root>/platform/.github in the domain layout)
  # and a root CLAUDE.md. Deliberately NOT keyed on any app repo, which can be retired
  # (LSIOCatalog was) without the workspace root ceasing to be the root.
  local not_root="${ROOT} does not look like the ${ORG} workspace root"
  local gh_dir="" cand
  for cand in "${ROOT}/platform/.github" "${ROOT}/.github"; do
    if [ -e "${cand}/.git" ]; then gh_dir="$cand"; break; fi
  done
  if [ -z "$gh_dir" ]; then
    [ -d "${ROOT}/.github" ] || die "${not_root} (missing .github/); also looked for platform/.github/"
    die "${not_root} (.github/ is not a git clone)"
  fi
  command -v git >/dev/null 2>&1 || die "git is not on PATH; cannot check the workspace root"
  local origin_url org_lc
  # --git-dir, not -C: with a broken .github/.git, -C would fall through to an enclosing repo.
  origin_url="$(git --git-dir="${gh_dir}/.git" remote get-url origin 2>/dev/null || true)"
  [ -n "$origin_url" ] || die "${not_root} (could not read the origin remote of .github/; MSYS_NO_PATHCONV=1 can cause this)"
  # Strip https credentials (user:token@) only when they contain no '/', so the exact
  # comparison below still pins the host to github.com.
  origin_url="$(printf '%s' "$origin_url" | tr '[:upper:]' '[:lower:]' | tr -d '\r' | sed -E 's#^https://[^/@]+@#https://#')"
  org_lc="$(printf '%s' "$ORG" | tr '[:upper:]' '[:lower:]')"
  local ok=0 prefix suffix
  for prefix in "https://github.com/" "git@github.com:" "ssh://git@github.com/"; do
    for suffix in "" ".git"; do
      [ "$origin_url" = "${prefix}${org_lc}/.github${suffix}" ] && ok=1
    done
  done
  [ "$ok" = 1 ] || die "${not_root} (.github/ origin is not ${ORG}/.github)"
  [ -f "${ROOT}/CLAUDE.md" ] || die "${not_root} (missing CLAUDE.md)"
}
assert_safe_root

# ---------- path helpers ----------
to_posix() {
  if command -v cygpath >/dev/null 2>&1; then
    cygpath -u "$1" 2>/dev/null || printf '%s' "$1"
  else
    printf '%s' "$1"
  fi
}
norm_path() {
  local p="$1" d b
  [ -n "$p" ] || { printf ''; return 0; }
  if [ -d "$p" ]; then (cd "$p" 2>/dev/null && pwd -P) || printf '%s' "$(to_posix "$p")"
  else
    d="$(dirname -- "$p")"; b="$(basename -- "$p")"
    (cd "$d" 2>/dev/null && printf '%s/%s' "$(pwd -P)" "$b") || printf '%s' "$(to_posix "$p")"
  fi
}
lc_path() {
  case "$(uname -s 2>/dev/null || echo unknown)" in
    MINGW*|MSYS*|CYGWIN*) printf '%s' "$1" | tr 'A-Z' 'a-z' ;;
    *) printf '%s' "$1" ;;
  esac
}
is_within() { # root path
  local r p
  r="$(lc_path "$1")"; p="$(lc_path "$2")"
  case "$p" in "$r"/*) return 0 ;; esac
  return 1
}
is_protected_base_name() {
  case "$1" in .claude|CLAUDE.md|CLAUDE.local.md|"$ROOT_MARKER") return 0 ;; esac
  return 1
}
is_domain_dir_name() {
  local d
  for d in "${DOMAIN_DIRS[@]}"; do [ "$d" = "$1" ] && return 0; done
  return 1
}
is_structural_name() { # a name that is part of the expected layout, never an orphan
  [ "$1" = "$WORKTREES_DIR" ] && return 0
  is_domain_dir_name "$1"
}
structural_case_variant() { # name -> prints the layout folder it differs from only in letter case
  local c lc_n
  lc_n="$(printf '%s' "$1" | tr 'A-Z' 'a-z')"
  for c in "${DOMAIN_DIRS[@]}" "$WORKTREES_DIR"; do
    if [ "$lc_n" = "$c" ] && [ "$1" != "$c" ]; then printf '%s' "$c"; return 0; fi
  done
  return 1
}
count_git_checkouts() { # dir [mindepth] -> git repositories at or below dir, at ANY depth; '?' when it cannot be searched
  # A repository is a clone or worktree (a .git file or directory) or a bare repository (a
  # directory holding HEAD, objects/ and refs/ -- found through its objects/, with .git trees
  # pruned so a clone's own .git/objects is not mistaken for one). MINDEPTH is the shallowest
  # .git that counts: 1 includes dir/.git itself, 2 skips it (a worktree about to be removed
  # legitimately has one; only checkouts INSIDE it matter). No depth limit: a clone buried at
  # backup/a/b/c/Clone is still real work, and du already walks the whole tree.
  local d="$1" mind="${2:-1}" n=0 o b gits objects
  if [ -L "$d" ] || [ ! -d "$d" ]; then printf '0'; return 0; fi
  gits="$(find "$d" -mindepth "$mind" -name .git -prune -print 2>/dev/null)" || { printf '?'; return 0; }
  objects="$(find "$d" \( -name .git -prune \) -o \( -type d -name objects -print \) 2>/dev/null)" || { printf '?'; return 0; }
  while IFS= read -r o; do
    if [ -n "$o" ]; then n=$((n + 1)); fi
  done <<< "$gits"
  while IFS= read -r o; do
    [ -n "$o" ] || continue
    b="${o%/*}"
    if [ -f "${b}/HEAD" ] && [ -d "${b}/refs" ]; then n=$((n + 1)); fi
  done <<< "$objects"
  printf '%s' "$n"
}
count_registered_below() { # dir -> registered worktrees of any scanned repo strictly below dir
  # ALL_WTS_FILE already holds the paths in lc_path form (collect_registered_worktrees), so this
  # is one norm_path + one lc_path and a pure-bash prefix match per line: it runs for every
  # worktree and branch, and every extra process is expensive under Git Bash.
  local d lc_nd w n=0
  d="$1"
  { [ -d "$d" ] && [ -s "$ALL_WTS_FILE" ]; } || { printf '0'; return 0; }
  lc_nd="$(lc_path "$(norm_path "$d")")"
  while IFS= read -r w; do
    [ -n "$w" ] || continue
    case "$w" in "$lc_nd"/*) n=$((n + 1)) ;; esac   # strictly below: the worktree itself does not match
  done < "$ALL_WTS_FILE"
  printf '%s' "$n"
}
WTS_UNKNOWN=""   # clones whose worktrees git cannot list (collect_registered_worktrees)
no_number() { # value -> 0 when it is not a plain number: '?', or nothing at all when the check died
  case "$1" in ''|*[!0-9]*) return 0 ;; esac
  return 1
}
nested_work_below() { # dir mindepth -> how many checkouts/bare repos/registered worktrees it holds; '?' when nobody can tell
  local a b
  a="$(count_git_checkouts "$1" "$2")"
  b="$(count_registered_below "$1")"
  if no_number "$a" || no_number "$b"; then printf '?'
  elif [ "$a" -ge "$b" ] && [ "$a" -gt 0 ]; then printf '%s' "$a"
  elif [ "$b" -gt 0 ]; then printf '%s' "$b"
  elif [ -n "$WTS_UNKNOWN" ]; then printf '?'
  else printf '0'; fi
}
nested_unknown() { # -> the reason that goes with '?'
  printf 'could not check for git checkouts inside it (%s)' \
    "${WTS_UNKNOWN:+git cannot list the worktrees of ${WTS_UNKNOWN}, or }a part of it cannot be searched"
}
lacks_line() { # line; stdin -> 0 only when the text was read and does not hold this line
  local rc=0
  grep -Fxq -- "$1" || rc=$?
  [ "$rc" -eq 1 ]
}

# ---------- gh ----------
GH_STATE="no"
if [ "$NO_GH" -eq 0 ] && command -v "$GH_BIN" >/dev/null 2>&1; then
  if "$GH_BIN" auth status >/dev/null 2>&1; then
    GH_STATE="yes"
    remaining="$("$GH_BIN" api rate_limit --jq '.resources.graphql.remaining' 2>/dev/null || true)"
    case "$remaining" in
      ''|*[!0-9]*) : ;;
      *) [ "$remaining" -lt 20 ] && GH_STATE="limited" ;;
    esac
  fi
fi
[ "$NO_GH" -eq 1 ] && GH_STATE="no"

# ---------- scan state ----------
SCAN_ID="$(date -u +%Y%m%dT%H%M%SZ)-$$"
TMPD="$(mktemp -d 2>/dev/null || mktemp -d -t cleanws)"
ITEMS_FILE="${TMPD}/items.tsv"
PR_DIR="${TMPD}/prs"
WTS_FILE="${TMPD}/worktrees.txt"
ALL_WTS_FILE="${TMPD}/all-worktrees.txt"   # every registered worktree of every clone (lc_path form), known before any scan
REPOS_FILE="${TMPD}/repos.tsv"       # name<TAB>path of every clone that is scanned
DUPS_FILE="${TMPD}/repo-dups.tsv"    # name<TAB>path of a second clone of an already-scanned repo
mkdir -p "$PR_DIR"
: > "$ITEMS_FILE"
: > "$WTS_FILE"
: > "$ALL_WTS_FILE"
: > "$REPOS_FILE"
: > "$DUPS_FILE"
cleanup() { rm -rf "$TMPD" 2>/dev/null || true; }
trap cleanup EXIT

REMOVE_N=0
APPROVE_N=0
KEEP_N=0
MERGED_N=0
PENDING_N=0
ACTIVE_N=0
STALE_N=0
ORPHAN_N=0

marker() {
  printf '%s\n' "$1"
  if [ -n "$REPORT" ]; then printf '%s\n' "$1" >> "$REPORT"; fi
}

# emit: item_id kind repo suggested path state action branch tip age on_remote
#       pr_state pr_number dirty ignored sensitive size mtime fingerprint note [secret_files]
emit() {
  local line fp
  local id="$1" kind="$2" repo="$3" sugg="$4" path="$5" state="$6" action="$7"
  local branch="$8" tip="$9" age="${10}" on_remote="${11}" pr_state="${12}"
  local pr_number="${13}" dirty="${14}" ignored="${15}" sensitive="${16}"
  local size="${17}" mtime="${18}"
  fp="${19}"
  local note="${20}"
  line="${id}${TAB}${kind}${TAB}${repo}${TAB}${sugg}${TAB}${path}${TAB}${state}${TAB}${action}${TAB}${branch}${TAB}${tip}${TAB}${age}${TAB}${on_remote}${TAB}${pr_state}${TAB}${pr_number}${TAB}${dirty}${TAB}${ignored}${TAB}${sensitive}${TAB}${size}${TAB}${mtime}${TAB}${fp}${TAB}${note}${TAB}${21:-}"
  printf '%s\n' "$line" >> "$ITEMS_FILE"
  case "$action" in
    remove|repoint) REMOVE_N=$((REMOVE_N + 1)) ;;
    approve) APPROVE_N=$((APPROVE_N + 1)) ;;
    *) KEEP_N=$((KEEP_N + 1)) ;;
  esac
  case "$state" in
    merged) MERGED_N=$((MERGED_N + 1)) ;;
    pending|pending-detached) PENDING_N=$((PENDING_N + 1)) ;;
    active|keep-dirty|keep-gh) ACTIVE_N=$((ACTIVE_N + 1)) ;;
    stale|redundant) STALE_N=$((STALE_N + 1)) ;;
    orphan|stray|orphan-link) ORPHAN_N=$((ORPHAN_N + 1)) ;;
  esac
  local target="$path"
  [ -n "$branch" ] && [ "$branch" != "DETACHED" ] && target="$branch"
  if [ "$FORMAT" = "table" ]; then
    printf '%-58s %-14s %-9s %-34s %-16s %s\n' "$id" "$repo" "$kind" "$target" "$state" "$action"
  fi
  marker "@@ITEM${TAB}${line}"
}

# ---------- git facts ----------
hidden_edits() { # path -> why a change may be hidden from `git status`; empty when none is
  # `git update-index --skip-worktree` and `--assume-unchanged` hide a change from `git status`.
  # A flagged file that cannot be compared counts as changed, and a check that fails as a finding.
  local list flagged want have rc=0 failed="could not check for hidden edits (skip-worktree or assume-unchanged)"
  list="$(git -C "$1" -c core.quotePath=false ls-files -v -s 2>/dev/null)" || { printf '%s' "$failed"; return 0; }
  flagged="$(grep -E '^(S|[a-z]) ' <<< "$list")" || rc=$?
  if [ "$rc" -gt 1 ]; then printf '%s' "$failed"; return 0; fi
  [ -n "$flagged" ] || return 0
  want="$(cut -d ' ' -f3 <<< "$flagged")" || { printf '%s' "$failed"; return 0; }
  if have="$(cut -f2- <<< "$flagged" | git -C "$1" hash-object --stdin-paths 2>/dev/null)" && [ "$want" = "$have" ]; then return 0; fi
  if [ "$(git -C "$1" config --type=bool core.sparseCheckout 2>/dev/null || true)" = "true" ]; then
    printf 'sparse checkout: files that git leaves out cannot be told from hidden edits'
  else
    printf 'a file marked skip-worktree or assume-unchanged differs or is missing, which git status does not show (see git ls-files -v)'
  fi
}

DIRTY=""
DIRTY_WHY=""
read_dirty() { # path -> sets DIRTY (clean|crlf|dirty) and, for dirty, DIRTY_WHY. "clean" only when git said so.
  local p="$1" st
  DIRTY="dirty"; DIRTY_WHY="uncommitted changes"
  st="$(git -C "$p" status --porcelain=v1 --untracked-files=all 2>/dev/null)" || {
    DIRTY_WHY="could not check for uncommitted changes (git status failed)"; return 0
  }
  case "$st" in *'??'*) return 0 ;; esac
  if [ -n "$st" ]; then
    git -C "$p" diff --ignore-cr-at-eol --quiet 2>/dev/null || return 0
    git -C "$p" diff --cached --ignore-cr-at-eol --quiet 2>/dev/null || return 0
  fi
  DIRTY_WHY="$(hidden_edits "$p")" || DIRTY_WHY="could not check for hidden edits"
  if [ -n "$DIRTY_WHY" ]; then return 0; fi
  if [ -n "$st" ]; then DIRTY="crlf"; else DIRTY="clean"; fi
}

BUSY_SECONDS=86400

worktree_busy() { # worktree path -> why a session may be working in it; empty when nothing says so
  # Whatever cannot be answered is a reason too: a wrong "in use" keeps a folder a little longer,
  # a wrong "not in use" deletes it under a running session.
  local wt="$1" gd f log last now
  if [ ! -f "${wt}/.git" ]; then
    printf 'the folder or its .git file is missing, so its state is unknown'; return 0
  fi
  # In a worktree .git is a file; locks and the log live in <clone>/.git/worktrees/<name>/.
  gd="$(git -C "$wt" rev-parse --absolute-git-dir 2>/dev/null)" || gd=""
  gd="${gd%$'\r'}"
  if [ -z "$gd" ] || [ ! -d "$gd" ]; then
    printf 'git cannot read it, so its state is unknown'; return 0
  fi
  for f in "$gd"/*.lock "${gd}/locked"; do
    if [ -e "$f" ]; then printf 'git lock file %s present' "$(basename -- "$f")"; return 0; fi
  done
  # The newest entry of any line, not the date of a file: `git status` rewrites the index.
  log="${gd}/logs/HEAD"
  last="$(awk -F '\t' '{ n = split($1, w, " "); if (n > 1 && w[n-1] ~ /^[0-9]+$/ && w[n-1] + 0 > m) m = w[n-1] + 0 } END { printf "%.0f", m }' "$log" 2>/dev/null)" || last=0
  # git empties a log whose entries have all expired; then its own date bounds the last entry.
  if [ -f "$log" ] && [ ! -s "$log" ]; then last="$(stat -c %Y "$log" 2>/dev/null || echo 0)"; fi
  if [ "${last:-0}" -eq 0 ]; then
    printf 'its git log (logs/HEAD) cannot be read, so its last use is unknown'; return 0
  fi
  now="$(date +%s)"
  if [ $((now - last)) -lt "$BUSY_SECONDS" ]; then
    printf 'its git log (logs/HEAD) has an entry younger than 24 hours'
  fi
  return 0
}

folder_links() { # dir -> the links to folders inside it (first five, relative); empty when there are none
  # A link whose target is missing counts too: nobody can tell what it pointed at. So does a part
  # that cannot be searched.
  local d="$1" l out="" n=0 incomplete=0 list="${TMPD}/links.lst"
  find "$d" -type l -print0 > "$list" 2>/dev/null || incomplete=1
  while IFS= read -r -d '' l; do
    if [ -d "$l" ] || [ ! -e "$l" ]; then
      n=$((n + 1))
      if [ "$n" -le 5 ]; then out="${out}${out:+, }${l#"$d"/}"; fi
    fi
  done < "$list"
  if [ "$n" -gt 5 ]; then out="${out} and $((n - 5)) more"; fi
  if [ "$incomplete" -eq 1 ]; then out="${out}${out:+, }(a part of it cannot be searched)"; fi
  printf '%s' "$out" | tr '\t\r\n' '???'
}

BLOCK_REASON=""
worktree_blocked() { # path branch tip secret_files [quick] -> 0 and BLOCK_REASON when the worktree must stay; sets DIRTY
  # The search for nested checkouts and links takes long, and a session can commit meanwhile. So it
  # comes first, and what a session changes is looked at last. "quick" is only that last part.
  local wt="$1" branch="$2" tip="$3" approved="$4" part="${5:-all}" n sens names head_now
  BLOCK_REASON=""
  if [ ! -d "$wt" ]; then BLOCK_REASON="the path no longer exists"; return 0; fi
  read_dirty "$wt"
  if [ "$DIRTY" = "dirty" ]; then BLOCK_REASON="${DIRTY_WHY/#uncommitted changes/working tree is dirty now}"; return 0; fi
  if [ "$part" = "all" ]; then
    # Git ignores ignored content when it judges a worktree clean, so removing this one would also
    # delete any checkout, bare repo or registered worktree of any clone that sits inside it.
    n="$(nested_work_below "$wt" 2)"
    if no_number "$n"; then BLOCK_REASON="$(nested_unknown)"; return 0; fi
    if [ "$n" -gt 0 ]; then
      BLOCK_REASON="contains ${n} nested git checkout(s)/worktree(s); removing it would delete them"; return 0
    fi
    BLOCK_REASON="$(folder_links "$wt")"
    if [ -n "$BLOCK_REASON" ]; then BLOCK_REASON="holds a link to a folder: ${BLOCK_REASON}"; return 0; fi
    # Git deletes ignored files without a trace: only those a human has approved by name may go.
    read -r n sens names <<< "$(ignored_info "$wt")"
    if [ "$sens" != "no" ] && [ "$sens" != "yes" ]; then
      BLOCK_REASON="its ignored files could not be checked"; return 0
    fi
    if [ "$sens" = "yes" ] && [ "$names" != "$approved" ]; then
      BLOCK_REASON="holds ignored sensitive files that nobody has approved: ${names} -- only --apply with a decisions file may remove them"; return 0
    fi
    read_dirty "$wt"
    if [ "$DIRTY" = "dirty" ]; then BLOCK_REASON="${DIRTY_WHY/#uncommitted changes/working tree is dirty now}"; return 0; fi
  fi
  BLOCK_REASON="$(worktree_busy "$wt")"
  if [ -n "$BLOCK_REASON" ]; then BLOCK_REASON="may be in use: ${BLOCK_REASON}"; return 0; fi
  # Exit 1 means "on no branch"; anything else is an error.
  head_now="$(git -C "$wt" symbolic-ref --quiet HEAD 2>/dev/null)" || { if [ $? -eq 1 ]; then head_now="DETACHED"; else head_now="?"; fi; }
  if [ "${head_now#refs/heads/}" != "$branch" ]; then
    BLOCK_REASON="another branch is checked out than at the scan"; return 0
  fi
  if [ -z "$tip" ] || [ "$(git -C "$wt" rev-parse HEAD 2>/dev/null || true)" != "$tip" ]; then
    BLOCK_REASON="its HEAD is no longer the commit of the scan"; return 0
  fi
  return 1
}

remove_worktree() { # repo_dir path branch tip secret_files -> 0 removed; 1 kept (BLOCK_REASON says why); 2 failed
  # The caller has just run the full check. Only line-ending noise (crlf) may be forced away;
  # anything else is left for git to refuse.
  local repo_dir="$1" wt="$2" branch="$3" tip="$4" approved="$5" force
  if worktree_blocked "$wt" "$branch" "$tip" "$approved" quick; then return 1; fi
  force=(); if [ "$DIRTY" = "crlf" ]; then force=(--force); fi
  if git -C "$repo_dir" worktree remove ${force[@]+"${force[@]}"} "$wt" >/dev/null 2>&1; then return 0; fi
  sleep 2 2>/dev/null || true
  # Two seconds are enough for a new commit, and the first try may have removed a part.
  if worktree_blocked "$wt" "$branch" "$tip" "$approved"; then return 2; fi
  force=(); if [ "$DIRTY" = "crlf" ]; then force=(--force); fi
  if git -C "$repo_dir" worktree remove ${force[@]+"${force[@]}"} "$wt" >/dev/null 2>&1; then return 0; fi
  BLOCK_REASON="locked or permission denied"
  return 2
}

branch_in_use() { # repo_dir branch -> 0 when a worktree has it checked out, a rebase or bisect needs it, or nobody can tell
  local common f g list
  list="$(git -C "$1" worktree list --porcelain 2>/dev/null)" || return 0
  lacks_line "branch refs/heads/$2" <<< "$list" || return 0
  # During a rebase or bisect the worktree itself is on no branch.
  common="$(git -C "$1" rev-parse --git-common-dir 2>/dev/null)" || return 0
  case "$common" in /*|[A-Za-z]:*) ;; *) common="$1/${common}" ;; esac
  for f in "$common" "$common"/worktrees/*; do
    for g in "$f"/rebase-merge/head-name "$f"/rebase-merge/update-refs "$f"/rebase-apply/head-name; do
      [ -e "$g" ] || continue
      lacks_line "refs/heads/$2" < "$g" 2>/dev/null || return 0
    done
    if [ -e "$f/BISECT_START" ]; then lacks_line "$2" < "$f/BISECT_START" 2>/dev/null || return 0; fi
  done
  return 1
}

delete_branch() { # repo_dir branch tip -> 0 deleted; 1 kept (BLOCK_REASON says why); 2 failed
  # `git branch -D` deletes whatever the branch points at by now. update-ref compares and deletes in one step.
  local ref="refs/heads/$2"
  BLOCK_REASON=""
  if branch_in_use "$1" "$2"; then
    BLOCK_REASON="branch is checked out in a worktree, or a rebase or bisect there needs it"; return 1
  fi
  if git -C "$1" update-ref --no-deref -d "$ref" "$3" >/dev/null 2>&1; then
    git -C "$1" config --local --remove-section "branch.$2" >/dev/null 2>&1 || true
    return 0
  fi
  if [ "$(git -C "$1" rev-parse --verify --quiet "$ref" 2>/dev/null || true)" != "$3" ]; then
    BLOCK_REASON="the branch no longer points at the commit of the scan"; return 1
  fi
  return 2
}

secret_names() { # stdin: file names, one per line -> those that look like secrets or private notes, comma-separated
  local found rc=0
  found="$(grep -Ei '(^|/)([^/]*\.env|\.env[^/]*|\.?secrets[^/]*(/.*)?|[^/]*credentials?(\.(json|ya?ml|toml|ini|cfg|conf|txt|csv|xml|db))?|\.(npmrc|pypirc|netrc)|_netrc|CLAUDE\.local\.md|[^/]*\.secret\.ya?ml|[^/]*\.(pem|key|ppk|p12|pfx|agekey)|([^/]*_)?(rsa|ed25519|ecdsa)|config\.db)"?$')" || rc=$?
  if [ "$rc" -gt 1 ]; then printf '(the file names cannot be checked)'; return 0; fi
  [ -n "$found" ] || return 0
  tr '\t\r' '??' <<< "$found" | awk '{ printf "%s%s", (NR > 1 ? ", " : ""), $0 }' || printf '(the file names cannot be checked)'
}

# A fingerprint part that could not be worked out is "=?". It never counts as "unchanged":
# such an item is refused, even when the approved scan had the same "=?".
secrets_mark() { # names -> fingerprint part: another set of secret files than the approved one is a changed state
  local sum
  [ -n "$1" ] || return 0
  sum="$(printf '%s' "$1" | cksum)" || sum=""
  sum="${sum%% *}"
  printf '|secrets=%s' "${sum:-?}"
}

folder_mark() { # leftover file or folder -> fingerprint part: number of files, links among them, newest date of anything in it
  # The date of the folder itself does not change when a file deep inside it is edited.
  local mark
  mark="$(find "$1" -printf '%y %T@\n' 2>/dev/null | awk '
    $1 != "d" { n++ } $1 == "l" { l++ } $2 + 0 > m { m = $2 + 0; newest = $2 }
    END { printf "files=%d|links=%d|newest=%s", n, l, newest }')" || mark=""
  case "$mark" in
    files=[0-9]*'|links='[0-9]*'|newest='[0-9]*) printf '%s' "$mark" ;;
    *) printf 'files=?' ;;
  esac
}

leftover_changed() { # path fingerprint -> 0 and BLOCK_REASON unless it is provably as at the scan
  local mark; mark="$(folder_mark "$1")"
  BLOCK_REASON=""
  case "$mark" in ''|*'=?'*) BLOCK_REASON="could not check whether something in it changed after the scan"; return 0 ;; esac
  case "$2" in *"|${mark}"*) return 1 ;; esac
  BLOCK_REASON="something in it changed after the scan"
}

folder_secrets() { # leftover file or folder without git -> names of the files in it that look like secrets
  local list
  if [ ! -d "$1" ]; then printf '%s\n' "${1##*/}" | secret_names; return 0; fi
  list="$(find "$1" -mindepth 1 ! -type d -printf '%P\n' 2>/dev/null)" || printf '(a part of it cannot be searched) '
  printf '%s\n' "$list" | secret_names
}

ignored_info() { # path -> "count sensitive names": names of the ignored files that look like secrets
  # Names only: the files are never opened. quotePath=false, or git would print a name with a
  # non-ASCII letter in quotes and escapes.
  local p="$1" list n=0 sens="no" names=""
  list="$(git -C "$p" -c core.quotePath=false ls-files --others --ignored --exclude-standard 2>/dev/null)" || {
    printf '0 yes (the ignored files cannot be listed)'; return 0
  }
  if [ -n "$list" ]; then
    n="$(printf '%s\n' "$list" | wc -l | tr -d ' ')" || n=""
    n="${n:-?}"   # never empty: the names are the third word
    names="$(printf '%s\n' "$list" | secret_names)"
    if [ -n "$names" ]; then sens="yes"; fi
  fi
  printf '%s %s %s' "$n" "$sens" "$names"
}

commit_age_days() { # git-dir-or-ref, ref
  local repo="$1" ref="$2" ct now
  ct="$(git -C "$repo" log -1 --format=%ct "$ref" 2>/dev/null || true)"
  case "$ct" in ''|*[!0-9]*) printf '?'; return 0 ;; esac
  now="$(date +%s)"
  printf '%s' $(( (now - ct) / 86400 ))
}

contained_in_base() { # repo tip -> base ref name or empty
  local repo="$1" tip="$2" base
  for base in origin/dev origin/main origin/master; do
    git -C "$repo" show-ref --verify --quiet "refs/remotes/$base" 2>/dev/null || continue
    if git -C "$repo" merge-base --is-ancestor "$tip" "$base" 2>/dev/null; then
      printf '%s' "$base"; return 0
    fi
  done
  return 1
}

on_remote() { # repo tip -> yes|no
  local repo="$1" tip="$2"
  if [ -n "$(git -C "$repo" for-each-ref --contains "$tip" --count=1 \
        --format='%(refname:short)' refs/remotes/origin 2>/dev/null || true)" ]; then
    printf 'yes'
  else
    printf 'no'
  fi
}

default_base_branch() {
  local repo="$1"
  for b in dev main master; do
    git -C "$repo" show-ref --verify --quiet "refs/remotes/origin/$b" 2>/dev/null && { printf '%s' "$b"; return; }
  done
  printf 'main'
}

load_prs() { # repo path -> PR_DIR/<name>.tsv (number, head, state, draft, mergedAt, headOid)
  local repo="$1" rn f
  rn="$(basename "$repo")"
  f="${PR_DIR}/${rn}.tsv"
  : > "$f"
  [ "$GH_STATE" = "yes" ] || return 0
  "$GH_BIN" pr list --repo "${ORG}/${rn}" --state all --limit 300 \
    --json number,headRefName,state,isDraft,mergedAt,headRefOid \
    --jq '.[] | [(.number|tostring), .headRefName, .state, (.isDraft|tostring), (.mergedAt // ""), (.headRefOid // "")] | @tsv' \
    >> "$f" 2>/dev/null || true
}

pr_lookup() { # repo branch -> "STATE<TAB>number<TAB>headOid" or empty
  local repo="$1" br="$2" rn f line
  rn="$(basename "$repo")"; f="${PR_DIR}/${rn}.tsv"
  [ -f "$f" ] || return 0
  line="$(awk -F '\t' -v b="$br" '$2==b {last=$0} END {if (last!="") print last}' "$f")"
  [ -n "$line" ] || return 0
  printf '%s%s%s%s%s' \
    "$(printf '%s' "$line" | cut -f3)" "$TAB" \
    "$(printf '%s' "$line" | cut -f1)" "$TAB" \
    "$(printf '%s' "$line" | cut -f6)"
}

is_merged_ref() { # repo branch tip -> 0 merged; sets PR_STATE/PR_NUM globals via pr_lookup
  local repo="$1" br="$2" tip="$3" line state head
  contained_in_base "$repo" "$tip" >/dev/null && return 0
  [ "$GH_STATE" = "yes" ] || return 1
  line="$(pr_lookup "$repo" "$br")"
  [ -n "$line" ] || return 1
  state="$(printf '%s' "$line" | cut -f1)"
  head="$(printf '%s' "$line" | cut -f3)"
  [ "$state" = "MERGED" ] || return 1
  [ "$head" = "$tip" ] && return 0
  git -C "$repo" merge-base --is-ancestor "$tip" "$head" 2>/dev/null
}

merged_pr_contains() { # repo tip -> 0 if tip is part of a merged PR's history
  local repo="$1" tip="$2" rn f _num _head state _draft _merged oid
  [ "$GH_STATE" = "yes" ] || return 1
  rn="$(basename "$repo")"; f="${PR_DIR}/${rn}.tsv"
  [ -f "$f" ] || return 1
  while IFS="$TAB" read -r _num _head state _draft _merged oid; do
    [ "$state" = "MERGED" ] || continue
    [ -n "$oid" ] || continue
    [ "$oid" = "$tip" ] && return 0
    git -C "$repo" merge-base --is-ancestor "$tip" "$oid" 2>/dev/null && return 0
  done < "$f"
  return 1
}

worktree_path_for_branch() { # branch; stdin: worktree list --porcelain -> path of the worktree that has it checked out
  awk -v b="refs/heads/$1" '
    /^worktree / { p=substr($0,10) }
    /^branch / && $2==b { print p; exit }'
}

registered_path() { # normalized path -> 0 if registered anywhere
  ! lacks_line "$1" < "$WTS_FILE"
}

# ---------- repo discovery ----------
# Clones are found flat (<root>/<repo>) and grouped (<root>/<domain>/<repo>), so repos can
# move into their domain folder one at a time. A repo present at both places is scanned at its
# domain path (the target layout) and the flat copy is reported, never silently ignored.
name_listed() { # file name -> 0 if column 1 of the tab-separated file holds the name
  awk -F "$TAB" -v n="$2" '$1==n {f=1} END {exit f?0:1}' "$1"
}

discover_repos() {
  local flat="${TMPD}/repos.flat" dom="${TMPD}/repos.domain" p q name
  : > "$flat"; : > "$dom"; : > "$REPOS_FILE"; : > "$DUPS_FILE"
  # Walk the names as they are on disk (not the canonical names), so a folder that differs from
  # a domain name only in letter case is never silently treated as that domain -- it is
  # reported as a protected case-variant instead (see scan_orphans).
  for p in "$ROOT"/*/; do
    name="$(basename "${p%/}")"
    if [ -d "${p}.git" ]; then
      printf '%s\t%s\n' "$name" "${p%/}" >> "$flat"
    elif is_domain_dir_name "$name"; then
      for q in "${p}"*/; do
        if [ -d "${q}.git" ]; then printf '%s\t%s\n' "$(basename "${q%/}")" "${q%/}" >> "$dom"; fi
      done
    fi
  done
  while IFS="$TAB" read -r name p; do
    if name_listed "$dom" "$name"; then printf '%s\t%s\n' "$name" "$p" >> "$DUPS_FILE"
    else printf '%s\t%s\n' "$name" "$p" >> "$REPOS_FILE"; fi
  done < "$flat"
  while IFS="$TAB" read -r name p; do
    if name_listed "$REPOS_FILE" "$name"; then printf '%s\t%s\n' "$name" "$p" >> "$DUPS_FILE"
    else printf '%s\t%s\n' "$name" "$p" >> "$REPOS_FILE"; fi
  done < "$dom"
}

collect_registered_worktrees() { # every registered worktree of every clone, before any item is judged
  # scan_worktree must know about ALL worktrees (of any repo) lying inside the one it is judging,
  # including those of repos scanned later, so this runs for every clone up front.
  local rn rp wl line f
  : > "$ALL_WTS_FILE"
  for f in "$REPOS_FILE" "$DUPS_FILE"; do
    while IFS="$TAB" read -r rn rp; do
      [ -n "$rp" ] || continue
      wl="$(git -C "$rp" worktree list --porcelain 2>/dev/null)" || {
        WTS_UNKNOWN="${WTS_UNKNOWN}${WTS_UNKNOWN:+, }${rn}"; continue
      }
      while IFS= read -r line; do
        line="${line%$'\r'}"
        case "$line" in
          "worktree "*) printf '%s\n' "$(lc_path "$(norm_path "$(to_posix "${line#worktree }")")")" >> "$ALL_WTS_FILE" ;;
        esac
      done <<< "$wl"
    done < "$f"
  done
}

repo_dir_for() { # repo name -> path of the clone that was scanned
  local p
  p="$(awk -F "$TAB" -v n="$1" '$1==n {print $2; exit}' "$REPOS_FILE" 2>/dev/null || true)"
  printf '%s' "${p:-${ROOT}/$1}"
}

scan_duplicate_clones() {
  local name p chosen
  while IFS="$TAB" read -r name p; do
    [ -n "$name" ] || continue
    chosen="$(repo_dir_for "$name")"
    emit "dup:${name}:${p#"${ROOT}"/}" duplicate "$name" "$name" "$p" duplicate keep \
      "" "" "?" "no" "" "" "dup" "0" "no" "0" "0" "exists|dup|${p}" \
      "second clone of ${name}; ${chosen#"${ROOT}"/} is the one scanned. Finish the move or remove this copy by hand (reported only)"
  done < "$DUPS_FILE"
}

suggested_repo() {
  local name="$1" c
  for c in StackHull MediaRefinery Uploadarr Memberarr HomeAssistant MikroTik_Systems \
           Proxmox_Systems ARCRunner eeveespotifyreincarnated .github; do
    case "$name" in "${c}"|"${c}"-*|"${c}"_*) printf '%s' "$c"; return 0 ;; esac
  done
  case "$name" in
    cs-*|wp*|CS*|CognitiveSystems*|Stackhull*|stackhull-*) printf 'StackHull' ;;
    uploadarr-*) printf 'Uploadarr' ;;
    memberarr-*) printf 'Memberarr' ;;
    mediarefinery-*) printf 'MediaRefinery' ;;
    .github-*) printf '.github' ;;
    template-*) printf 'template' ;;
    *) printf 'workspace' ;;
  esac
}

# ---------- scan ----------
scan_worktree() { # repo primary_path wt_path head branch detached locked same_names
  local repo="$1" primary="$2" wt="$3" head="$4" branch="$5" detached="$6" locked="$7"
  local npath rel rn state action age dirty ign ign_n ign_sens ign_files sz mt name suffix tip id
  npath="$(norm_path "$wt")"
  rn="$(basename "$repo")"
  name="$(basename "$wt")"
  id="wt:${rn}:${name}"
  # Two worktrees of one clone may have the same folder name; then the id carries the path.
  if grep -Fxq -- "$name" <<< "$8"; then id="wt:${rn}:${npath#"${ROOT}"/}"; fi
  is_within "$ROOT" "$npath" || {
    emit "$id" worktree "$rn" "$rn" "$npath" outside-root keep \
      "${branch:-DETACHED}" "$head" '?' '?' '' '' 'outside-root' '0' 'no' '' '' \
      "exists|${branch:-DETACHED}|${head}|outside" "registered worktree outside the workspace root"
    return 0
  }
  [ -n "$branch" ] || branch="DETACHED"
  tip="$head"
  age="$(commit_age_days "$wt" "$tip")"
  read_dirty "$wt"; dirty="$DIRTY"
  read -r ign_n ign_sens ign_files <<< "$(ignored_info "$wt")"
  local remote pr_state pr_num pr_line
  remote="$(on_remote "$repo" "$tip")"
  pr_state=""; pr_num=""
  if [ "$GH_STATE" = "yes" ] && [ "$branch" != "DETACHED" ]; then
    pr_line="$(pr_lookup "$repo" "$branch")"
    [ -n "$pr_line" ] && { pr_state="$(printf '%s' "$pr_line" | cut -f1)"; pr_num="$(printf '%s' "$pr_line" | cut -f2)"; }
  fi

  local fp="exists|${branch}|${tip}|${dirty}"
  fp="${fp}$(secrets_mark "$ign_files")"
  # Without its .git file nothing git says is about this worktree; worktree_busy reports that.
  if [ "$dirty" = "dirty" ] && [ -f "${wt}/.git" ]; then
    state="keep-dirty"; action="keep"
    emit "$id" worktree "$rn" "$rn" "$npath" "$state" "$action" "$branch" "$tip" \
      "$age" "$remote" "$pr_state" "$pr_num" "$dirty" "$ign_n" "$ign_sens" "" "" "$fp" \
      "${DIRTY_WHY} (${ign_n} ignored files${ign_sens:+, sensitive ignored=${ign_sens}})" "$ign_files"
    return 0
  fi
  local busy; busy="$(worktree_busy "$wt")"
  if [ "$locked" = "1" ]; then busy="locked with 'git worktree lock'"; fi
  if [ -n "$busy" ]; then
    emit "$id" worktree "$rn" "$rn" "$npath" active keep "$branch" "$tip" \
      "$age" "$remote" "$pr_state" "$pr_num" "$dirty" "$ign_n" "$ign_sens" "" "" "$fp" \
      "may be in use, kept: ${busy}" "$ign_files"
    return 0
  fi
  # Removing a worktree removes everything inside it, and git does not look at IGNORED content
  # (an ignored .claude/worktrees/<x>) when it decides the worktree is clean. So a worktree that
  # holds another checkout -- a registered worktree of any clone, a full clone, a bare repo --
  # is never removable, whatever its own branch state: that nested work would go with it.
  local nested; nested="$(nested_work_below "$wt" 2)"
  if no_number "$nested"; then
    emit "$id" worktree "$rn" "$rn" "$npath" protected keep "$branch" "$tip" \
      "$age" "$remote" "$pr_state" "$pr_num" "$dirty" "$ign_n" "$ign_sens" "" "" "${fp}|nested=?" \
      "$(nested_unknown), kept" "$ign_files"
    return 0
  fi
  if [ "$nested" -gt 0 ]; then
    emit "$id" worktree "$rn" "$rn" "$npath" protected keep "$branch" "$tip" \
      "$age" "$remote" "$pr_state" "$pr_num" "$dirty" "$ign_n" "$ign_sens" "" "" "${fp}|nested=${nested}" \
      "contains ${nested} nested git checkout(s)/worktree(s) (ignored content that git does not count as changes); removing it would delete them, so it is reported only -- remove or move the nested ones first" "$ign_files"
    return 0
  fi
  local links; links="$(folder_links "$wt")"
  if [ -n "$links" ]; then
    emit "$id" worktree "$rn" "$rn" "$npath" protected keep "$branch" "$tip" \
      "$age" "$remote" "$pr_state" "$pr_num" "$dirty" "$ign_n" "$ign_sens" "" "" "${fp}|links" \
      "holds a link to a folder: ${links}; removing the worktree could empty the folder behind it -- remove only the link by hand (Windows: rmdir without /S), then scan again" "$ign_files"
    return 0
  fi
  if [ "$branch" = "DETACHED" ]; then
    if contained_in_base "$repo" "$tip" >/dev/null; then
      state="merged"; action="remove"
    elif merged_pr_contains "$repo" "$tip"; then
      # commits belong to a merged PR but a squash merge leaves them off the base's
      # ancestry: removal is approval-only and rescues the tip first
      state="pending-detached"; action="approve"
    elif [ "$remote" = "yes" ]; then
      state="redundant"; action="approve"
    elif [ "$age" = "?" ] || [ "$age" -le "$ACTIVE_DAYS" ]; then
      state="active"; action="keep"
    else
      state="pending-detached"; action="approve"
    fi
  elif is_merged_ref "$repo" "$branch" "$tip"; then
    state="merged"; action="remove"
  elif [ "$pr_state" = "OPEN" ]; then
    state="pending"; action="approve"
  elif [ "$dirty" = "crlf" ]; then
    state="crlf"; action="approve"
  elif [ "$remote" = "yes" ]; then
    state="pending"; action="approve"
  elif [ "$age" = "?" ] || [ "$age" -le "$ACTIVE_DAYS" ]; then
    state="active"; action="keep"
  else
    state="stale"; action="approve"
  fi
  local wnote="worktree removal only; branch remains in the clone"
  [ "$branch" = "DETACHED" ] && wnote="worktree removal only; unique commits are preserved on a rescue branch"
  if [ "$action" = "keep" ] && [ "$age" = "?" ]; then wnote="the date of its last commit cannot be read, kept"; fi
  emit "$id" worktree "$rn" "$rn" "$npath" "$state" "$action" "$branch" "$tip" \
    "$age" "$remote" "$pr_state" "$pr_num" "$dirty" "$ign_n" "$ign_sens" "" "" "$fp" \
    "$wnote" "$ign_files"
}

scan_repo() { # repo path
  local repo="$1" rn name wt head br det locked prun branch tip cur base age dirty
  local ign_n ign_sens remote pr_state pr_num pr_line state action fp primary header_printed=0
  rn="$(basename "$repo")"
  name="$rn"
  header() {
    if [ "$header_printed" -eq 0 ] && [ "$FORMAT" = "table" ]; then log "== ${name} =="; fi
    header_printed=1
    return 0
  }
  if [ "$DO_FETCH" -eq 1 ]; then git -C "$repo" fetch origin --quiet 2>/dev/null || true; fi
  local wt_text
  wt_text="$(git -C "$repo" worktree list --porcelain 2>/dev/null)" || {
    header
    emit "co:${rn}:?" checkout "$rn" "$rn" "$repo" protected keep "" "" "?" "?" "" "" "?" "0" "no" "" "" \
      "exists|worktrees=?" "git cannot list the worktrees of this clone, so nothing of it is judged or removed"
    return 0
  }
  load_prs "$repo"

  local first=1 same_names
  same_names="$(awk '
    /^worktree / && n++ { sub(/\r$/, ""); sub(/^worktree /, ""); sub(/^.*[\/\\]/, ""); if (seen[$0]++ == 1) print }' <<< "$wt_text")"
  while IFS="$US" read -r wt head br det locked prun; do
    [ -n "$wt" ] || continue
    wt="$(to_posix "$wt")"
    if [ "$first" -eq 1 ]; then first=0; primary="$wt"; printf '%s\n' "$(norm_path "$wt")" >> "$WTS_FILE"; continue; fi
    printf '%s\n' "$(norm_path "$wt")" >> "$WTS_FILE"
    header
    scan_worktree "$repo" "$primary" "$wt" "$head" "$br" "$det" "$locked" "$same_names"
  done < <(awk '
    function flush(){ if(path!="") printf "%s\037%s\037%s\037%s\037%s\037%s\n", path, head, branch, det, locked, prunable }
    $1=="worktree" { flush(); path=substr($0,10); head=""; branch=""; det=0; locked=0; prunable=0; next }
    $1=="HEAD" { head=$2 }
    $1=="branch" { branch=$2; sub("^refs/heads/","",branch) }
    $1=="detached" { det=1 }
    $1=="locked" { locked=1 }
    $1=="prunable" { prunable=1 }
    END { flush() }' <<< "$wt_text")

  # 2) primary checkout: report trunk dirtiness, re-point a parked merged branch
  # A repo with no commit yet makes rev-parse print "HEAD" AND fail: with `|| echo '?'` inside the
  # substitution that was two lines ("HEAD" newline "?") and a malformed co: record. Fail -> '?'.
  cur="$(git -C "$repo" rev-parse --abbrev-ref HEAD 2>/dev/null)" || cur='?'
  cur="${cur%%$'\n'*}"
  read_dirty "$repo"; dirty="$DIRTY"
  local dirty_why="uncommitted changes"   # also for line endings only
  if [ "$dirty" = "dirty" ]; then dirty_why="$DIRTY_WHY"; fi
  tip="$(git -C "$repo" rev-parse HEAD 2>/dev/null || true)"
  age="$(commit_age_days "$repo" HEAD)"
  remote="$(on_remote "$repo" "$tip")"
  pr_state=""; pr_num=""
  if [ "$GH_STATE" = "yes" ] && [ "$cur" != "?" ]; then
    pr_line="$(pr_lookup "$repo" "$cur")"
    [ -n "$pr_line" ] && { pr_state="$(printf '%s' "$pr_line" | cut -f1)"; pr_num="$(printf '%s' "$pr_line" | cut -f2)"; }
  fi
  fp="exists|${cur}|${tip}|${dirty}"
  case "$cur" in
    '?') : ;;
    dev|main|master)
      if [ "$dirty" = "dirty" ] || [ "$dirty" = "crlf" ]; then
        header
        emit "co:${rn}:${cur}" checkout "$rn" "$rn" "$repo" keep-dirty keep "$cur" "$tip" \
          "$age" "$remote" "$pr_state" "$pr_num" "$dirty" "0" "no" "" "" "$fp" \
          "primary clone on ${cur}: ${dirty_why} (never removed; needs a human)"
      fi
      ;;
    *)
      if [ "$dirty" = "dirty" ]; then
        state="keep-dirty"; action="keep"
      elif is_merged_ref "$repo" "$cur" "$tip"; then
        state="merged"; action="repoint"
      elif [ "$pr_state" = "OPEN" ] || [ "$remote" = "yes" ]; then
        state="pending"; action="keep"
      elif [ "$age" != "?" ] && [ "$age" -le "$ACTIVE_DAYS" ]; then
        state="active"; action="keep"
      else
        state="stale"; action="keep"
      fi
      header
      emit "co:${rn}:${cur}" checkout "$rn" "$rn" "$repo" "$state" "$action" "$cur" "$tip" \
        "$age" "$remote" "$pr_state" "$pr_num" "$dirty" "0" "no" "" "" "$fp" \
        "primary clone parked on a non-trunk branch$([ "$dirty" != "dirty" ] || printf ': %s' "$dirty_why")"
      ;;
  esac

  # 3) local branches (non-protected). A merged branch is always reported so it can be
  # deleted after its worktree is removed (worktrees are applied first); an unmerged
  # branch checked out in a worktree is covered by that worktree's item.
  local cur_branch
  cur_branch="$(git -C "$repo" symbolic-ref --quiet --short HEAD 2>/dev/null || true)"
  while IFS="$US" read -r br tip; do
    [ -n "$br" ] || continue
    case "$br" in dev|main|master) continue ;; esac
    # the branch checked out in the primary clone is handled as a co: checkout item
    [ -n "$cur_branch" ] && [ "$br" = "$cur_branch" ] && continue
    local checked_out=0 merged=0 wt_path="" wt_dirty=0 wt_nested=0 wt_kept=""
    # the whole line: fix/notes is not checked out because fix/notes-ui is
    grep -Fxq -- "branch refs/heads/${br}" <<< "$wt_text" && checked_out=1
    is_merged_ref "$repo" "$br" "$tip" && merged=1
    if [ "$checked_out" -eq 1 ] && [ "$merged" -eq 0 ]; then continue; fi
    if [ "$checked_out" -eq 1 ]; then
      wt_path="$(worktree_path_for_branch "$br" <<< "$wt_text")"
      if [ -n "$wt_path" ] && [ -f "${wt_path}/.git" ]; then
        read_dirty "$wt_path"
        if [ "$DIRTY" = "dirty" ]; then wt_dirty=1; fi
      fi
      # a worktree holding nested checkouts is never removed (see scan_worktree), so the branch
      # it has checked out cannot be deleted either
      if [ -n "$wt_path" ] && [ -d "$wt_path" ] &&
         [ "$(nested_work_below "$wt_path" 2)" != "0" ]; then
        wt_nested=1
      fi
      # whatever else keeps the worktree (it may be in use, it holds a link to a folder, ...) keeps its branch too
      wt_kept="$(awk -F "$TAB" -v r="$rn" -v b="$br" '$2=="worktree" && $3==r && $8==b && $7=="keep" {print $6; exit}' "$ITEMS_FILE")"
    fi
    remote="$(on_remote "$repo" "$tip")"
    age="$(commit_age_days "$repo" "$br")"
    pr_state=""; pr_num=""
    if [ "$GH_STATE" = "yes" ]; then
      pr_line="$(pr_lookup "$repo" "$br")"
      [ -n "$pr_line" ] && { pr_state="$(printf '%s' "$pr_line" | cut -f1)"; pr_num="$(printf '%s' "$pr_line" | cut -f2)"; }
    fi
    local br_dirty="clean"; [ "$wt_dirty" -eq 1 ] && br_dirty="dirty"
    fp="exists|${br}|${tip}|${br_dirty}"
    if [ "$merged" -eq 1 ] && [ "$wt_dirty" -eq 1 ]; then
      state="keep-dirty"; action="keep"
    elif [ "$merged" -eq 1 ] && [ "$wt_nested" -eq 1 ]; then
      state="protected"; action="keep"
    elif [ "$merged" -eq 1 ] && [ -n "$wt_kept" ]; then
      state="$wt_kept"; action="keep"
    elif [ "$merged" -eq 1 ]; then
      state="merged"; action="remove"
    elif [ "$pr_state" = "OPEN" ]; then
      state="pending"; action="keep"
    elif [ "$remote" = "yes" ]; then
      state="pending"; action="keep"
    elif [ "$age" != "?" ] && [ "$age" -le "$ACTIVE_DAYS" ]; then
      state="active"; action="keep"
    elif [ "$GH_STATE" != "yes" ]; then
      state="keep-gh"; action="keep"
    else
      state="stale"; action="keep"
    fi
    header
    local br_note="unmerged branches are kept; only merged branches are deleted"
    if [ "$checked_out" -eq 1 ] && [ "$merged" -eq 1 ] && [ "$wt_dirty" -eq 1 ]; then
      br_note="merged, but checked out in ${wt_path##*/}, which is kept: ${DIRTY_WHY}"
    elif [ "$checked_out" -eq 1 ] && [ "$merged" -eq 1 ] && [ "$wt_nested" -eq 1 ]; then
      br_note="merged, but checked out in ${wt_path##*/}, which holds nested git checkouts, or cannot be searched for them, and is kept (so is this branch)"
    elif [ "$checked_out" -eq 1 ] && [ "$merged" -eq 1 ] && [ -n "$wt_kept" ]; then
      br_note="merged, but checked out in ${wt_path##*/}, which is kept (${wt_kept}; so is this branch)"
    elif [ "$checked_out" -eq 1 ] && [ "$merged" -eq 1 ]; then
      br_note="merged; deletable once its worktree is removed (applied first)"
    fi
    emit "br:${rn}:${br}" branch "$rn" "$rn" "$repo" "$state" "$action" "$br" "$tip" \
      "$age" "$remote" "$pr_state" "$pr_num" "$br_dirty" "0" "no" "" "" "$fp" \
      "$br_note"
  done < <(git -C "$repo" for-each-ref --format="%(refname:short)${US}%(objectname)" refs/heads 2>/dev/null || true)

  return 0
}

scan_link_entry() { # id repo path: a symlink/junction met while looking for leftovers
  # Recorded under its OWN path, never the resolved one (norm_path would give the link's target,
  # which can be any folder of the root), and as a kind that --apply never accepts.
  local id="$1" rn="$2" p="$3" mt
  mt="$(stat -c %Y "$p" 2>/dev/null || echo 0)"
  emit "$id" orphan-link "$rn" "$rn" "$p" orphan-link keep \
    "" "" "?" "no" "" "" "link" "0" "no" "0" "$mt" "exists|link|${mt}" \
    "symlink/junction; reported only, never removed, and nothing behind it is scanned or offered"
  return 0
}

ONLY_LINKS_NOTE="holds no files, only a link (symlink/junction), so it is not empty; reported only -- remove the link by hand if nobody needs it"
LEFT_MARK=""
LEFT_KEEP=""
read_leftover() { # leftover file or folder -> sets LEFT_MARK and LEFT_KEEP (why it may not be offered; empty when it may)
  local files links
  LEFT_MARK="$(folder_mark "$1")"; LEFT_KEEP=""
  case "$LEFT_MARK" in
    ''|*'=?'*) LEFT_MARK="files=?"; LEFT_KEEP="cannot be read completely, so a change in it would go unnoticed; reported only"; return 0 ;;
  esac
  files="${LEFT_MARK#files=}"; files="${files%%|*}"
  links="${LEFT_MARK#*|links=}"; links="${links%%|*}"
  if [ "$files" -gt 0 ] && [ "$files" -eq "$links" ]; then LEFT_KEEP="$ONLY_LINKS_NOTE"; fi
}

scan_stray_dirs() { # repo path: unregistered dirs under <repo>/.claude/worktrees/
  local repo="$1" rn p npath name sz mt nested lnk wtbase secrets sens
  rn="$(basename "$repo")"
  # A link on the way in (<repo>/.claude, <repo>/.claude/worktrees) or as an entry is only a
  # link: norm_path resolves it, so a "remnant" recorded from it would be its TARGET -- any
  # folder of the root, a tracked src/ or the desk's CLAUDE.md -- and removing the remnant would
  # delete that. Reported, never offered.
  for lnk in ".claude" ".claude/worktrees"; do
    if [ -L "${repo}/${lnk}" ]; then
      scan_link_entry "sw:${rn}:${lnk}" "$rn" "${repo}/${lnk}"
      return 0
    fi
  done
  [ -d "${repo}/.claude/worktrees" ] || return 0
  wtbase="$(norm_path "${repo}/.claude/worktrees")"
  for p in "${repo}/.claude/worktrees"/*; do
    [ -e "$p" ] || [ -L "$p" ] || continue
    name="$(basename "$p")"
    if [ -L "$p" ]; then
      scan_link_entry "sw:${rn}:.claude/worktrees/${name}" "$rn" "$p"
      continue
    fi
    npath="$(norm_path "$p")"
    registered_path "$npath" && continue
    mt="$(stat -c %Y "$p" 2>/dev/null || echo 0)"
    # Not a link, yet it must still resolve to a direct child of <repo>/.claude/worktrees/.
    if [ "$(lc_path "$(dirname -- "$npath")")" != "$(lc_path "$wtbase")" ]; then
      emit "sw:${rn}:.claude/worktrees/${name}" stray "$rn" "$rn" "$npath" protected keep \
        "" "" "?" "no" "" "" "elsewhere" "0" "no" "0" "$mt" "exists|elsewhere|${mt}" \
        "resolves outside ${rn}/.claude/worktrees/ (${npath}); reported only"
      continue
    fi
    # A remnant is only a remnant when nothing inside it is a git repository, at any depth: a
    # worktree whose registration was lost (dir/.git), or a clone left deeper down
    # (leftover/sub/Clone2/.git), is real work. Reported, never offered for removal.
    nested="$(nested_work_below "$p" 1)"
    if no_number "$nested"; then
      emit "sw:${rn}:.claude/worktrees/${name}" stray "$rn" "$rn" "$npath" protected keep \
        "" "" "?" "no" "" "" "unknown" "0" "no" "0" "$mt" "exists|git-nested=?|${mt}" "$(nested_unknown); reported only"
      continue
    fi
    if [ "$nested" -gt 0 ]; then
      emit "sw:${rn}:.claude/worktrees/${name}" stray "$rn" "$rn" "$npath" protected keep \
        "" "" "?" "no" "" "" "git-nested" "0" "no" "0" "$mt" "exists|git-nested|${nested}|${mt}" \
        "contains ${nested} git checkout(s)/repo(s) (at its top level or deeper), so it is not a plain worktree remnant; reported only, may hold unpushed work -- move or remove it by hand"
      continue
    fi
    read_leftover "$p"
    if [ -n "$LEFT_KEEP" ]; then
      emit "sw:${rn}:.claude/worktrees/${name}" stray "$rn" "$rn" "$npath" protected keep \
        "" "" "?" "no" "" "" "kept" "0" "no" "0" "$mt" "exists|kept|${mt}|${LEFT_MARK}" "$LEFT_KEEP"
      continue
    fi
    sz="$(du -sk "$p" 2>/dev/null | cut -f1)" || sz=0
    secrets="$(folder_secrets "$p")"; sens="no"
    if [ -n "$secrets" ]; then sens="yes"; fi
    emit "sw:${rn}:.claude/worktrees/${name}" stray "$rn" "$rn" "$npath" stray approve \
      "" "" "?" "no" "" "" "orphan-worktree" "0" "$sens" "$sz" "$mt" "exists|${sz}|${mt}|${LEFT_MARK}$(secrets_mark "$secrets")" \
      "unregistered worktree remnant under .claude/worktrees/" "$secrets"
  done
  return 0
}

scan_orphan_entry() { # path id-name in_worktrees(0|1): classify one leftover entry
  local p="$1" idname="$2" in_wt="$3" npath sugg mt kind sz note gits secrets sens="no"
  npath="$(norm_path "$p")"
  if registered_path "$npath"; then return 0; fi   # registered worktree (handled per repo)
  sugg="$(suggested_repo "$(basename "$p")")"
  mt="$(stat -c %Y "$p" 2>/dev/null || echo 0)"
  if [ ! -L "$p" ] && [ -e "$p/.git" ]; then
    # An unregistered git checkout. Outside _worktrees/ a worktree stub is skipped (as it
    # always was); inside it can only be a worktree whose registration was lost (moved
    # without `git worktree repair`) and may hold unpushed work, so it is reported, never
    # offered for removal.
    if [ "$in_wt" -eq 1 ]; then
      emit "od:${idname}" orphan "$sugg" "$sugg" "$npath" protected keep \
        "" "" "?" "no" "" "" "git-checkout" "0" "no" "0" "$mt" "exists|git|${mt}" \
        "unregistered git checkout inside ${WORKTREES_DIR}/ (moved without 'git worktree repair'?); reported only, may hold unpushed work"
    fi
    return 0
  fi
  if [ -L "$p" ]; then
    emit "od:${idname}" orphan-link "$sugg" "$sugg" "$npath" orphan-link keep \
      "" "" "?" "no" "" "" "link" "0" "no" "0" "$mt" "exists|link|${mt}" \
      "symlink/junction; reported only, never removed"
    return 0
  fi
  if [ -d "$p" ]; then
    # A folder that holds git repositories at any depth (apps/group/<clone>, a typo'd domain
    # folder, _worktrees/<dir>/<worktree>, backup/a/b/c/<clone>, a bare mirror.git, ...) is not
    # scratch: removing it would destroy clones and any unpushed work in them. Report it,
    # never offer it.
    gits="$(nested_work_below "$p" 1)"
    if no_number "$gits"; then
      emit "od:${idname}" orphan "$sugg" "$sugg" "$npath" protected keep \
        "" "" "?" "no" "" "" "unknown" "0" "no" "0" "$mt" "exists|git-nested=?|${mt}" "$(nested_unknown); reported only"
      return 0
    fi
    if [ "$gits" -gt 0 ]; then
      emit "od:${idname}" orphan "$sugg" "$sugg" "$npath" protected keep \
        "" "" "?" "no" "" "" "git-nested" "0" "no" "0" "$mt" "exists|git-nested|${gits}|${mt}" \
        "contains ${gits} git checkout(s) or bare repo(s) below its top level, so it is not a plain scratch folder; reported only, may hold unpushed work -- move or remove it by hand"
      return 0
    fi
  fi
  read_leftover "$p"
  if [ -n "$LEFT_KEEP" ]; then
    emit "od:${idname}" orphan "$sugg" "$sugg" "$npath" protected keep \
      "" "" "?" "no" "" "" "kept" "0" "no" "0" "$mt" "exists|kept|${mt}|${LEFT_MARK}" "$LEFT_KEEP"
    return 0
  fi
  kind="file"; if [ -d "$p" ]; then kind="dir"; fi
  sz="$(du -sk "$p" 2>/dev/null | cut -f1)" || sz=0
  note="no live git metadata"
  case "$LEFT_MARK" in 'files=0|'*) note="empty directory remnant" ;; esac
  secrets="$(folder_secrets "$p")"
  if [ -n "$secrets" ]; then sens="yes"; fi
  emit "od:${idname}" orphan "$sugg" "$sugg" "$npath" orphan approve \
    "" "" "?" "no" "" "" "$kind" "0" "$sens" "${sz:-0}" "$mt" "exists|${sz:-0}|${mt}|${LEFT_MARK}$(secrets_mark "$secrets")" \
    "$note" "$secrets"
  return 0
}

scan_structural_dir() { # path name: the children of a domain folder or of _worktrees/
  local dir="$1" dname="$2" in_wt=0 p name
  if [ "$dname" = "$WORKTREES_DIR" ]; then in_wt=1; fi
  for p in "$dir"/*; do
    [ -e "$p" ] || [ -L "$p" ] || continue
    name="$(basename "$p")"
    if is_protected_base_name "$name"; then continue; fi   # the desk's CLAUDE.md / .claude
    # a clone is scanned as a repo; in _worktrees/ a clone is not expected, so it is reported
    if [ "$in_wt" -eq 0 ] && [ -d "$p/.git" ]; then continue; fi
    scan_orphan_entry "$p" "${dname}/${name}" "$in_wt"
  done
  return 0
}

scan_case_variant() { # path name canonical: a root folder named like a layout folder in other case
  local p="$1" name="$2" canon="$3" npath sugg mt gits
  npath="$(norm_path "$p")"
  sugg="$(suggested_repo "$name")"
  mt="$(stat -c %Y "$p" 2>/dev/null || echo 0)"
  gits="$(count_git_checkouts "$p")"
  emit "od:${name}" orphan "$sugg" "$sugg" "$npath" protected keep \
    "" "" "?" "no" "" "" "case-variant" "0" "no" "0" "$mt" "exists|case-variant|${gits}|${mt}" \
    "differs only in letter case from the layout folder '${canon}' (${gits} git checkout(s) inside); its contents are NOT scanned and it is never offered for removal -- rename it to '${canon}' by hand"
  return 0
}

scan_orphans() {
  local p name canon
  for p in "$ROOT"/*; do
    [ -e "$p" ] || [ -L "$p" ] || continue
    name="$(basename "$p")"
    if is_protected_base_name "$name"; then continue; fi
    if [ -d "$p/.git" ]; then continue; fi          # clone
    if [ ! -L "$p" ] && [ -d "$p" ] && canon="$(structural_case_variant "$name")"; then
      scan_case_variant "$p" "$name" "$canon"
      continue
    fi
    # The domain folders and _worktrees/ are the layout itself, not leftovers: look inside
    # them instead of offering them for deletion. (A link of that name is still just a link.)
    if [ ! -L "$p" ] && [ -d "$p" ] && is_structural_name "$name"; then
      scan_structural_dir "$p" "$name"
      continue
    fi
    scan_orphan_entry "$p" "$name" 0
  done
  return 0
}

run_scan() {
  local scan_epoch
  scan_epoch="$(date -u +%s)"
  marker "@@CLEANWS${TAB}v=2${TAB}mode=${MODE}${TAB}scan_id=${SCAN_ID}${TAB}root=${ROOT}${TAB}org=${ORG}${TAB}gh=${GH_STATE}${TAB}fetch=$([ "$DO_FETCH" -eq 1 ] && echo yes || echo no)${TAB}active_days=${ACTIVE_DAYS}"
  [ "$FORMAT" = "table" ] && { log "clean-workspace: mode=${MODE}  root=${ROOT}  gh=${GH_STATE}  scan_id=${SCAN_ID}"; log ""; }

  discover_repos
  collect_registered_worktrees
  # A while-read loop, not mapfile (bash 4+ only; macOS ships 3.2), and every expansion of the
  # array is guarded: an empty array is an unbound variable under `set -u` before bash 4.4.
  local -a repo_paths=()
  local _rp
  while IFS= read -r _rp; do
    if [ -n "$_rp" ]; then repo_paths+=("$_rp"); fi
  done < <(cut -f2 "$REPOS_FILE")
  if [ "$FORMAT" = "table" ]; then
    log "repos: ${#repo_paths[@]} scanned ($(grep -c . "$DUPS_FILE" || true) duplicate clone(s) reported); layout: flat <root>/<repo> or <root>/<domain>/<repo>"
    log ""
  fi

  local repo
  if [ "${#repo_paths[@]}" -gt 0 ]; then
    for repo in "${repo_paths[@]}"; do
      scan_repo "$repo"
    done

    # stray/unregistered worktree remnants inside clones
    for repo in "${repo_paths[@]}"; do
      scan_stray_dirs "$repo"
    done
  fi

  scan_duplicate_clones
  scan_orphans

  marker "@@PLAN${TAB}remove=${REMOVE_N}${TAB}approve=${APPROVE_N}${TAB}keep=${KEEP_N}"
  log ""
  log "clean-workspace: ${REMOVE_N} provably-merged leftover(s); ${APPROVE_N} approval-only candidate(s); ${KEEP_N} kept."
}

# ---------- decisions ----------
DEC_SCAN_ID=""
DEC_APPROVED_BY=""
DEC_APPROVED_AT=""
DEC_REMOVE_IDS="${TMPD}/remove_ids.txt"
: > "$DEC_REMOVE_IDS"

epoch_from_stamp() { # YYYYMMDDTHHMMSS (UTC) -> epoch seconds; days-from-civil, no external date
  local s="$1" y m d hh mm ss era yoe doy doe days
  y=$((10#${s:0:4})); m=$((10#${s:4:2})); d=$((10#${s:6:2}))
  hh=$((10#${s:9:2})); mm=$((10#${s:11:2})); ss=$((10#${s:13:2}))
  if [ "$m" -le 2 ]; then y=$((y - 1)); m=$((m + 9)); else m=$((m - 3)); fi   # March-based year
  era=$((y / 400))
  yoe=$((y - era * 400))
  doy=$(( (153 * m + 2) / 5 + d - 1 ))
  doe=$((yoe * 365 + yoe / 4 - yoe / 100 + doy))
  days=$((era * 146097 + doe - 719468))
  printf '%s' $((days * 86400 + hh * 3600 + mm * 60 + ss))
}

load_decisions() {
  local line ver="" id decision fp note
  ver="$(head -n 1 "$DECISIONS" 2>/dev/null || true)"
  case "$ver" in
    '# clean-workspace-decisions v1'|'# clean-workspace-decisions v1'$'\r') ;;
    *) printf 'ERROR: decisions file is missing the v1 header\n' >&2; exit 3 ;;
  esac
  while IFS= read -r line; do
    case "$line" in
      '# scan_id:'*) DEC_SCAN_ID="$(printf '%s' "$line" | sed 's/^# scan_id:[[:space:]]*//' | tr -d '\r')" ;;
      '# approved_by:'*) DEC_APPROVED_BY="$(printf '%s' "$line" | sed 's/^# approved_by:[[:space:]]*//' | tr -d '\r')" ;;
      '# approved_at:'*) DEC_APPROVED_AT="$(printf '%s' "$line" | sed 's/^# approved_at:[[:space:]]*//' | tr -d '\r')" ;;
    esac
  done < "$DECISIONS"
  [ -n "$DEC_SCAN_ID" ] || { printf 'ERROR: decisions file has no scan_id\n' >&2; exit 3; }
  [ -n "$DEC_APPROVED_BY" ] || { printf 'ERROR: decisions file has no approved_by\n' >&2; exit 3; }
  [ -n "$DEC_APPROVED_AT" ] || { printf 'ERROR: decisions file has no approved_at\n' >&2; exit 3; }

  # freshness: scan_id embeds YYYYMMDDTHHMMSSZ. The age is computed with plain arithmetic (no
  # `date -d`, which only GNU date has: BSD/macOS date errored and the check was silently
  # skipped). A scan_id that does not carry a stamp cannot be aged, so it is refused.
  local stamp epoch now age_min
  stamp="$(printf '%s' "$DEC_SCAN_ID" | sed 's/-.*//' | sed 's/^\([0-9]\{8\}T[0-9]\{6\}\)Z$/\1/')"
  case "$stamp" in
    [0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]) ;;
    *) printf 'ERROR: decisions scan_id has no YYYYMMDDTHHMMSSZ timestamp, so its age cannot be checked: %s\n' "$DEC_SCAN_ID" >&2; exit 3 ;;
  esac
  epoch="$(epoch_from_stamp "$stamp")"
  now="$(date -u +%s)"
  age_min=$(( (now - epoch) / 60 ))
  [ "$age_min" -ge 0 ] || {
    printf 'ERROR: decisions scan_id is dated in the future (%s); re-scan and re-confirm\n' "$DEC_SCAN_ID" >&2
    exit 3
  }
  [ "$age_min" -le "$SCAN_MAX_AGE_MIN" ] || {
    printf 'ERROR: approved scan is %s minutes old (max %s); re-scan and re-confirm\n' \
      "$age_min" "$SCAN_MAX_AGE_MIN" >&2
    exit 3
  }

  local row
  while IFS= read -r row; do
    row="${row%$'\r'}"
    [ -n "$row" ] || continue
    case "$row" in '#'*) continue ;; esac
    id="$(printf '%s' "$row" | cut -f1)"
    decision="$(printf '%s' "$row" | cut -f2)"
    [ -n "$id" ] || continue
    [ "$decision" = "remove" ] || continue
    printf '%s\n' "$id" >> "$DEC_REMOVE_IDS"
  done < "$DECISIONS"
  [ -s "$DEC_REMOVE_IDS" ] || { printf 'ERROR: decisions file approves no removals\n' >&2; exit 3; }
}

lookup_item() { # id -> record line
  awk -F "$TAB" -v id="$1" 'index($0, id "\t")==1 {print; exit}' "$ITEMS_FILE"
}

validate_decisions() { # populates VALID_FILE of item records approved for action
  local id dup n rec kind state fp_stored fp_now
  # An id must mean one thing: a second row (a keep row too) or a second item with the same id
  # would let the approval of one item remove the other.
  dup="$(awk -F "$TAB" '{ sub(/\r$/, "") } /^#/ || $1 == "" { next } seen[$1]++ { print $1; exit }' "$DECISIONS")"
  if [ -n "$dup" ]; then
    printf 'ERROR: duplicate item in decisions file: %s\n' "$dup" >&2; exit 3
  fi
  while IFS= read -r id; do
    [ -n "$id" ] || continue
    n="$(cut -f1 "$ITEMS_FILE" | grep -Fxc -- "$id")" || true
    case "$n" in
      0|1) ;;
      '') printf 'ERROR: could not look up %s in the scan\n' "$id" >&2; exit 3 ;;
      *) printf 'ERROR: more than one item of the scan has this id, so it cannot be approved: %s\n' "$id" >&2; exit 3 ;;
    esac
    rec="$(lookup_item "$id")"
    if [ -z "$rec" ]; then
      printf 'ERROR: decisions file names an item that is not in the current scan: %s\n' "$id" >&2
      exit 3
    fi
    kind="$(printf '%s' "$rec" | cut -f2)"
    state="$(printf '%s' "$rec" | cut -f6)"
    fp_now="$(awk -F "$TAB" -v id="$id" 'index($0, id "\t")==1 {print $19; exit}' "$ITEMS_FILE")"
    case "$fp_now" in
      ''|*'=?'*) printf 'ERROR: the state of %s cannot be read completely, so it cannot be compared with the approved scan\n' "$id" >&2; exit 4 ;;
    esac
    case "$kind" in worktree|stray|checkout|branch|orphan) ;; *) printf 'ERROR: item is not removable: %s (%s)\n' "$id" "$kind" >&2; exit 3 ;; esac
    case "$state" in
      protected|outside-root) printf 'ERROR: item is protected: %s\n' "$id" >&2; exit 3 ;;
    esac
    # stored fingerprint lives in the decisions row
    fp_stored="$(awk -F "$TAB" -v id="$id" 'index($0, id "\t")==1 {sub(/\r$/, ""); print $3; exit}' "$DECISIONS")"
    if [ -z "$fp_stored" ]; then
      printf 'ERROR: no fingerprint (third column) in the decisions file for %s; copy it from the approved scan\n' "$id" >&2
      exit 3
    fi
    if [ "$fp_stored" != "$fp_now" ]; then
      printf 'ERROR: state changed since the approved scan for %s (fingerprint mismatch)\n' "$id" >&2
      exit 4
    fi
    printf '%s\n' "$rec" >> "${TMPD}/valid.tsv"
  done < "$DEC_REMOVE_IDS"
}

# ---------- apply ----------
ACT_OK=0
ACT_FAILED=0
ACT_REFUSED=0

action_marker() { # id result detail
  marker "@@ACTION${TAB}$1${TAB}result=$2${TAB}detail=$3"
}

safe_remove_path() { # path -> rm -rf, or mv to trash
  local p="$1"
  if [ -n "$TRASH_DIR" ]; then
    mkdir -p "$TRASH_DIR"
    mv -- "$p" "${TRASH_DIR}/$(basename "$p").$(date -u +%Y%m%dT%H%M%SZ)" 2>/dev/null
  else
    rm -rf -- "$p" 2>/dev/null
  fi
}

REPOINT_BASE=""
repoint_checkout() { # repo_dir branch -> 0 switched to REPOINT_BASE; 1 kept, 2 failed (BLOCK_REASON says why)
  BLOCK_REASON=""
  read_dirty "$1"
  if [ "$DIRTY" = "dirty" ]; then BLOCK_REASON="$DIRTY_WHY"; return 1; fi
  if [ "$(git -C "$1" symbolic-ref --quiet HEAD 2>/dev/null || true)" != "refs/heads/$2" ]; then
    BLOCK_REASON="another branch is checked out than at the scan"; return 1
  fi
  REPOINT_BASE="$(default_base_branch "$1")"
  if [ "$MODE" = "apply" ] && [ "$DRY_RUN" -eq 1 ]; then return 0; fi
  if ! git -C "$1" switch "$REPOINT_BASE" >/dev/null 2>&1 \
     && ! git -C "$1" switch -c "$REPOINT_BASE" --track "origin/${REPOINT_BASE}" >/dev/null 2>&1; then
    BLOCK_REASON="could not switch to ${REPOINT_BASE}"; return 2
  fi
  git -C "$1" merge --ff-only "origin/${REPOINT_BASE}" >/dev/null 2>&1 || true
}

apply_record() { # record line
  local id kind repo sugg path state action branch tip age remote pr_state pr_num dirty ign sens sz mt fp note secret_files
  local rec_us; rec_us="$(printf '%s' "$1" | tr '\t' '\037')"
  IFS="$US" read -r id kind repo sugg path state action branch tip age remote pr_state pr_num dirty ign sens sz mt fp note secret_files <<< "$rec_us"

  # An approval confirms what the scan offers; it cannot turn a "keep" into a removal.
  if [ "$action" = "keep" ]; then
    action_marker "$id" refused "the scan keeps it (${state}): ${note}"; ACT_REFUSED=$((ACT_REFUSED+1)); return 0
  fi

  case "$kind" in
    worktree)
      local repo_dir; repo_dir="$(repo_dir_for "$repo")"
      if worktree_blocked "$path" "$branch" "$tip" "$secret_files"; then
        action_marker "$id" refused "$BLOCK_REASON"; ACT_REFUSED=$((ACT_REFUSED+1)); return 0
      fi
      if [ "$DRY_RUN" -eq 1 ]; then action_marker "$id" kept "dry-run: would remove worktree ${path##*/}"; ACT_OK=$((ACT_OK+1)); return 0; fi
      if [ "$branch" = "DETACHED" ] && [ "$state" = "pending-detached" ]; then
        local rescue="cleanws/rescue/${repo}/$(basename "$path" | tr -c 'A-Za-z0-9._-' '-')-$(date -u +%Y%m%dT%H%M%SZ)"
        if ! git -C "$repo_dir" branch "$rescue" "$tip" >/dev/null 2>&1; then
          action_marker "$id" refused "could not create rescue branch"; ACT_REFUSED=$((ACT_REFUSED+1)); return 0
        fi
        note="$note; rescued as ${rescue}"
      fi
      local rc=0; remove_worktree "$repo_dir" "$path" "$branch" "$tip" "$secret_files" || rc=$?
      case "$rc" in
        0) action_marker "$id" removed "worktree ${path##*/}; branch/commits preserved (${note})"; ACT_OK=$((ACT_OK+1)) ;;
        1) action_marker "$id" refused "$BLOCK_REASON"; ACT_REFUSED=$((ACT_REFUSED+1)) ;;
        *) action_marker "$id" failed "git could not remove ${path}: ${BLOCK_REASON}"; ACT_FAILED=$((ACT_FAILED+1)) ;;
      esac
      ;;
    stray)
      is_within "$ROOT" "$path" || { action_marker "$id" refused "outside workspace root"; ACT_REFUSED=$((ACT_REFUSED+1)); return 0; }
      if is_protected_base_name "$(basename "$path")"; then action_marker "$id" refused "protected"; ACT_REFUSED=$((ACT_REFUSED+1)); return 0; fi
      # The recorded path must still be a plain directory sitting directly in
      # <repo>/.claude/worktrees/, reached through no link: a link (or a path that resolves
      # elsewhere) would send the removal to its target, which can be any folder of the root.
      local sw_repo sw_base; sw_repo="$(repo_dir_for "$repo")"
      if [ -L "$path" ] || [ -L "${sw_repo}/.claude" ] || [ -L "${sw_repo}/.claude/worktrees" ]; then
        action_marker "$id" refused "is, or is reached through, a symlink or junction"; ACT_REFUSED=$((ACT_REFUSED+1)); return 0
      fi
      sw_base="$(norm_path "${sw_repo}/.claude/worktrees")"
      if [ "$(lc_path "$(dirname -- "$path")")" != "$(lc_path "$sw_base")" ]; then
        action_marker "$id" refused "is not a direct child of ${repo}/.claude/worktrees/"; ACT_REFUSED=$((ACT_REFUSED+1)); return 0
      fi
      if [ -e "$path/.git" ]; then action_marker "$id" refused "live git metadata appeared"; ACT_REFUSED=$((ACT_REFUSED+1)); return 0; fi
      # Same nested check as for orphans, at any depth: leftover/sub/Clone2/.git is a clone.
      local stray_nested; stray_nested="$(nested_work_below "$path" 1)"
      if no_number "$stray_nested"; then
        action_marker "$id" refused "$(nested_unknown)"; ACT_REFUSED=$((ACT_REFUSED+1)); return 0
      fi
      if [ "$stray_nested" -gt 0 ]; then
        action_marker "$id" refused "contains ${stray_nested} git checkout(s)/repo(s)"; ACT_REFUSED=$((ACT_REFUSED+1)); return 0
      fi
      if leftover_changed "$path" "$fp"; then
        action_marker "$id" refused "$BLOCK_REASON"; ACT_REFUSED=$((ACT_REFUSED+1)); return 0
      fi
      if [ "$DRY_RUN" -eq 1 ]; then action_marker "$id" kept "dry-run: would remove ${path}"; ACT_OK=$((ACT_OK+1)); return 0; fi
      if safe_remove_path "$path"; then
        action_marker "$id" removed "stray worktree directory removed"; ACT_OK=$((ACT_OK+1))
      else
        action_marker "$id" failed "could not remove ${path}"; ACT_FAILED=$((ACT_FAILED+1))
      fi
      ;;
    checkout)
      local repo_dir rc=0; repo_dir="$(repo_dir_for "$repo")"
      repoint_checkout "$repo_dir" "$branch" || rc=$?
      case "$rc" in
        0) if [ "$DRY_RUN" -eq 1 ]; then action_marker "$id" kept "dry-run: would re-point ${branch}"
           else action_marker "$id" removed "checkout re-pointed [${branch}] -> ${REPOINT_BASE}"; fi
           ACT_OK=$((ACT_OK+1)) ;;
        1) action_marker "$id" refused "$BLOCK_REASON"; ACT_REFUSED=$((ACT_REFUSED+1)) ;;
        *) action_marker "$id" failed "$BLOCK_REASON"; ACT_FAILED=$((ACT_FAILED+1)) ;;
      esac
      ;;
    branch)
      local repo_dir; repo_dir="$(repo_dir_for "$repo")"
      if branch_in_use "$repo_dir" "$branch"; then
        action_marker "$id" refused "branch is checked out in a worktree, or a rebase or bisect there needs it"; ACT_REFUSED=$((ACT_REFUSED+1)); return 0
      fi
      if [ "$DRY_RUN" -eq 1 ]; then action_marker "$id" kept "dry-run: would delete branch ${branch}"; ACT_OK=$((ACT_OK+1)); return 0; fi
      local rc=0; delete_branch "$repo_dir" "$branch" "$tip" || rc=$?
      case "$rc" in
        0) action_marker "$id" removed "branch deleted; recover: git branch ${branch} ${tip}"; ACT_OK=$((ACT_OK+1)) ;;
        1) action_marker "$id" refused "$BLOCK_REASON"; ACT_REFUSED=$((ACT_REFUSED+1)) ;;
        *) action_marker "$id" failed "could not delete branch ${branch}"; ACT_FAILED=$((ACT_FAILED+1)) ;;
      esac
      ;;
    orphan)
      is_within "$ROOT" "$path" || { action_marker "$id" refused "outside workspace root"; ACT_REFUSED=$((ACT_REFUSED+1)); return 0; }
      if is_protected_base_name "$(basename "$path")"; then action_marker "$id" refused "protected"; ACT_REFUSED=$((ACT_REFUSED+1)); return 0; fi
      if [ "$(dirname "$path")" = "$ROOT" ] && { is_structural_name "$(basename "$path")" || structural_case_variant "$(basename "$path")" >/dev/null; }; then
        action_marker "$id" refused "part of the workspace layout"; ACT_REFUSED=$((ACT_REFUSED+1)); return 0
      fi
      if [ -e "$path/.git" ]; then action_marker "$id" refused "is a git checkout"; ACT_REFUSED=$((ACT_REFUSED+1)); return 0; fi
      # Re-checked at apply time (not only at scan time): a clone moved in since the scan, or a
      # nested one the scan never offered, must stop the removal.
      local nested_gits; nested_gits="$(nested_work_below "$path" 1)"
      if no_number "$nested_gits"; then
        action_marker "$id" refused "$(nested_unknown)"; ACT_REFUSED=$((ACT_REFUSED+1)); return 0
      fi
      if [ "$nested_gits" -gt 0 ]; then
        action_marker "$id" refused "contains ${nested_gits} git checkout(s) or bare repo(s)"; ACT_REFUSED=$((ACT_REFUSED+1)); return 0
      fi
      if leftover_changed "$path" "$fp"; then
        action_marker "$id" refused "$BLOCK_REASON"; ACT_REFUSED=$((ACT_REFUSED+1)); return 0
      fi
      if [ "$DRY_RUN" -eq 1 ]; then action_marker "$id" kept "dry-run: would remove ${path}"; ACT_OK=$((ACT_OK+1)); return 0; fi
      if safe_remove_path "$path"; then
        action_marker "$id" removed "orphan removed ($([ -n "$TRASH_DIR" ] && echo moved to trash || echo unrecoverable))"; ACT_OK=$((ACT_OK+1))
      else
        action_marker "$id" failed "could not remove ${path}"; ACT_FAILED=$((ACT_FAILED+1))
      fi
      ;;
    *)
      action_marker "$id" refused "unsupported kind ${kind}"; ACT_REFUSED=$((ACT_REFUSED+1)) ;;
  esac
  return 0
}

run_apply() {
  run_scan
  load_decisions
  : > "${TMPD}/valid.tsv"
  validate_decisions
  local rec
  # safe order: worktrees/strays -> checkout -> branches -> orphans
  for kind in worktree stray checkout branch orphan; do
    while IFS= read -r rec; do
      [ -n "$rec" ] || continue
      [ "$(printf '%s' "$rec" | cut -f2)" = "$kind" ] || continue
      apply_record "$rec"
    done < "${TMPD}/valid.tsv"
  done
  marker "@@SUMMARY${TAB}mode=apply${TAB}removed=${ACT_OK}${TAB}failed=${ACT_FAILED}${TAB}refused=${ACT_REFUSED}${TAB}scan_id=${SCAN_ID}"
  log ""
  log "clean-workspace: apply done — ${ACT_OK} action(s), ${ACT_FAILED} failed, ${ACT_REFUSED} refused."
  if [ "$ACT_FAILED" -gt 0 ] || [ "$ACT_REFUSED" -gt 0 ]; then return 5; fi
  return 0
}

# ---------- legacy prune (merged-only, same semantics as before) ----------
run_prune() {
  run_scan
  local rec id kind repo path branch tip rc
  while IFS= read -r rec; do
    [ -n "$rec" ] || continue
    id="$(printf '%s' "$rec" | cut -f1)"
    kind="$(printf '%s' "$rec" | cut -f2)"
    repo="$(printf '%s' "$rec" | cut -f3)"
    path="$(printf '%s' "$rec" | cut -f5)"
    branch="$(printf '%s' "$rec" | cut -f8)"
    tip="$(printf '%s' "$rec" | cut -f9)"
    case "$(printf '%s' "$rec" | cut -f7)" in remove|repoint) ;; *) continue ;; esac
    case "$kind" in
      worktree)
        # The scan is minutes old by now, so the worktree is looked at again, as --apply does.
        # No approval here, so no secret file is approved either.
        rc=0
        if worktree_blocked "$path" "$branch" "$tip" ""; then rc=1
        else remove_worktree "$(repo_dir_for "$repo")" "$path" "$branch" "$tip" "" || rc=$?; fi
        case "$rc" in
          0) note "removed worktree ${path##*/} [${branch}]"; ACT_OK=$((ACT_OK+1)) ;;
          1) note "KEPT worktree ${path##*/} [${branch}]: ${BLOCK_REASON}"; ACT_REFUSED=$((ACT_REFUSED+1)) ;;
          *) note "FAILED to remove worktree ${path##*/}: ${BLOCK_REASON}"; ACT_FAILED=$((ACT_FAILED+1)) ;;
        esac
        ;;
      checkout)
        rc=0; repoint_checkout "$(repo_dir_for "$repo")" "$branch" || rc=$?
        case "$rc" in
          0) note "re-pointed checkout [${branch}] -> ${REPOINT_BASE}"; ACT_OK=$((ACT_OK+1)) ;;
          1) note "KEPT checkout [${branch}] of ${repo}: ${BLOCK_REASON}"; ACT_REFUSED=$((ACT_REFUSED+1)) ;;
          *) note "FAILED to re-point checkout [${branch}] of ${repo}: ${BLOCK_REASON}"; ACT_FAILED=$((ACT_FAILED+1)) ;;
        esac
        ;;
      branch)
        rc=0; delete_branch "$(repo_dir_for "$repo")" "$branch" "$tip" || rc=$?
        case "$rc" in
          0) note "deleted branch ${branch} (was ${tip})"; ACT_OK=$((ACT_OK+1)) ;;
          1) note "KEPT branch ${branch}: ${BLOCK_REASON}"; ACT_REFUSED=$((ACT_REFUSED+1)) ;;
          *) note "FAILED to delete branch ${branch}"; ACT_FAILED=$((ACT_FAILED+1)) ;;
        esac
        ;;
    esac
  done < "$ITEMS_FILE"
  marker "@@SUMMARY${TAB}mode=prune${TAB}removed=${ACT_OK}${TAB}failed=${ACT_FAILED}${TAB}refused=${ACT_REFUSED}${TAB}scan_id=${SCAN_ID}"
  log ""
  log "clean-workspace: pruned ${ACT_OK} leftover(s); ${KEEP_N} kept for review."
  if [ "$ACT_FAILED" -gt 0 ] || [ "$ACT_REFUSED" -gt 0 ]; then return 5; fi
  return 0
}

# ---------- template ----------
run_template() {
  run_scan
  {
    printf '# clean-workspace-decisions v1\n'
    printf '# scan_id: %s\n' "$SCAN_ID"
    printf '# approved_by: \n'
    printf '# approved_at: \n'
    printf '# item_id\tdecision\tfingerprint\tnote\n'
    while IFS= read -r rec; do
      [ -n "$rec" ] || continue
      printf '%s\tkeep\t%s\t\n' \
        "$(printf '%s' "$rec" | cut -f1)" "$(printf '%s' "$rec" | cut -f19)"
    done < "$ITEMS_FILE"
  } > "$TEMPLATE_OUT"
  log "wrote decisions template: ${TEMPLATE_OUT}"
}

# ---------- verify ----------
run_verify() {
  local p q name qname extras="" n=0
  add_extra() { extras="${extras}${extras:+, }$1"; n=$((n + 1)); }
  for p in "$ROOT"/*; do
    [ -e "$p" ] || [ -L "$p" ] || continue
    name="$(basename "$p")"
    if is_protected_base_name "$name"; then continue; fi
    if [ -d "$p/.git" ]; then continue; fi
    if [ ! -L "$p" ] && [ -d "$p" ] && is_structural_name "$name"; then
      # A domain folder holds clones + its desk's CLAUDE.md/.claude; _worktrees/ holds only
      # worktrees (whether each is merged, pending or stale is --check's job, not verify's).
      for q in "$p"/*; do
        [ -e "$q" ] || [ -L "$q" ] || continue
        qname="$(basename "$q")"
        if [ "$name" = "$WORKTREES_DIR" ]; then
          if [ ! -L "$q" ] && [ -e "$q/.git" ]; then continue; fi
        else
          if is_protected_base_name "$qname"; then continue; fi
          if [ -d "$q/.git" ]; then continue; fi
        fi
        add_extra "${name}/${qname}"
      done
      continue
    fi
    add_extra "$name"
  done
  if [ "$n" -eq 0 ]; then
    marker "@@VERIFY${TAB}clean=yes${TAB}extras=none"
    log "clean-workspace: verify — base holds only repo clones (flat or in domain folders), ${WORKTREES_DIR}/, .claude + CLAUDE.md"
    return 0
  fi
  marker "@@VERIFY${TAB}clean=no${TAB}extras=${extras}"
  log "clean-workspace: verify — ${n} extra base entr(y/ies): ${extras}"
  return 1
}

# ---------- main ----------
case "$MODE" in
  check) run_scan ;;
  template) run_template ;;
  apply) run_apply ;;
  prune) run_prune ;;
  verify) run_verify ;;
esac
