#!/usr/bin/env bash
# Propagate the shared-core Claude Code layer (templates/_shared/.claude/agents +
# commands -- architect, qa-gatekeeper, reviewer, security-auditor, /execute, /qa,
# /prepush, /release) to the org's app repos.
#
# App repos have protected dev branches -- so this script pushes a FEATURE BRANCH and
# opens a PR to dev for each repo; auto-merge.yml takes it from there. Safe to run any
# time; repos already in sync produce no commit and no PR.
#
# StackHull joined the dev/main flow on 2026-12-21, so every target now PRs into dev
# and keeps .claude/ on dev (dev-only convention).
#
# Per-repo customization is preserved on merge: each target file keeps its own
# `description:` frontmatter line and everything below its `<!-- repo-specific -->`
# marker. Only the shared skeleton above the marker is refreshed.
#
# Text a repo wrote ABOVE its marker would be replaced. So a repo is only synced when the text
# above each marker (apart from the description line) is the current or an earlier version of the
# shared file. If it is not, the script prints the lines that would be lost and leaves that repo
# alone: move them below the marker there, or give them up with --replace-own-text <repo>.
#
# It sends out only what is merged: it stops when templates/_shared/.claude here differs from
# origin/master (an old checkout, a branch, a local edit).
#
# This script never touches: settings.json, domain-engineer agents, repo-specific
# commands, CLAUDE.md. New repos get the shared core at scaffold time from
# scripts/compose-template.sh, not from this script.
#
# Usage:
#   scripts/sync-shared-claude.sh                  # every default target repo
#   scripts/sync-shared-claude.sh Uploadarr        # one repo
#   scripts/sync-shared-claude.sh --replace-own-text Uploadarr Uploadarr
#                                                  # ... and give up its own text above the marker
#                                                  # (once per repo; the lines are still printed)
#
# Requires: gh (authenticated, repo scope), git.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SHARED_CLAUDE="${REPO_DIR}/templates/_shared/.claude"
WORK_DIR="$(mktemp -d)"
# `|| true`: on Windows a git subprocess can hold a handle open in $WORK_DIR briefly.
trap 'rm -rf "$WORK_DIR" 2>/dev/null || true' EXIT

repo_prefix() {
  case "$1" in
    MediaRefinery)    echo "mr" ;;
    Uploadarr)        echo "ua" ;;
    Memberarr)        echo "mb" ;;
    HomeAssistant)    echo "ha" ;;
    MikroTik_Systems) echo "mt" ;;
    Proxmox_Systems)  echo "px" ;;
    StackHull)        echo "sh" ;;
    *) echo "unknown/unsupported target repo: $1" >&2; exit 1 ;;
  esac
}

# Base branch the sync PR targets: dev for every consumer repo.
repo_base() {
  echo "dev"
}

# Paths relative to _shared/.claude/ on the source side and .claude/ on the target side.
SHARED_FILES=(
  "agents/architect.md"
  "agents/qa-gatekeeper.md"
  "agents/reviewer.md"
  "agents/security-auditor.md"
  "commands/execute.md"
  "commands/qa.md"
  "commands/prepush.md"
  "commands/release.md"
)

MARKER='<!-- repo-specific -->'
SHARED_REF="refs/remotes/origin/master"
REPLACE_OWN_TEXT=" "   # repo names between spaces

assert_shared_is_merged() { # stop unless templates/_shared/.claude is what origin/master holds
  local dir="templates/_shared/.claude" changed untracked
  if ! git -C "$REPO_DIR" fetch -q origin "+refs/heads/master:${SHARED_REF}"; then
    echo "ERROR: cannot fetch origin/master, so nobody can tell whether ${dir} is up to date; nothing was synced" >&2
    exit 1
  fi
  if ! changed="$(git -C "$REPO_DIR" diff --name-only "$SHARED_REF" -- "$dir")" ||
     ! untracked="$(git -C "$REPO_DIR" ls-files --others -- "$dir")"; then
    echo "ERROR: cannot compare ${dir} with origin/master; nothing was synced" >&2
    exit 1
  fi
  if [ -n "${changed}${untracked}" ]; then
    {
      echo "ERROR: ${dir} in ${REPO_DIR} is not what origin/master holds; nothing was synced."
      echo "An old, unmerged or local version would go to every repo. These files differ:"
      printf '%s\n' "$changed" "$untracked" | sed '/^$/d; s/^/    /'
      echo "Run this script from an up-to-date checkout of master without local changes."
    } >&2
    exit 1
  fi
}

shared_part() { # stdin: a file -> what merge_file replaces: up to the marker line, without the description line it keeps
  tr -d '\r' | awk -v marker="$MARKER" '
    past { next }   # read on to the end: leaving early could break the pipe
    !desc && /^description:/ { desc = 1; next }
    { print }
    index($0, marker) { past = 1 }'
}

own_text_above_marker() { # shared_rel target -> 0 when the target's shared part is no version of the shared file; prints the difference
  local rel="$1" target="$2" path="templates/_shared/.claude/$1" commits c mine version delta n best="" best_n=""
  [ -f "$target" ] || return 1
  grep -Fq -- "$MARKER" "$target" || return 1   # merge_file leaves such a file alone
  mine="$(shared_part < "$target")"
  # Anything that cannot be read counts as own text: a wrong stop costs a look, a wrong sync the text.
  commits="$(git -C "$REPO_DIR" log --format=%H "$SHARED_REF" -- "$path")" || commits=""
  for c in $commits; do
    version="$(git -C "$REPO_DIR" cat-file blob "${c}:${path}" 2>/dev/null | shared_part)" || continue
    if [ "$version" = "$mine" ]; then return 1; fi
    delta="$(diff <(printf '%s\n' "$version") <(printf '%s\n' "$mine") | grep '^[<>]' || true)"
    n="$(printf '%s\n' "$delta" | wc -l)"
    if [ -z "$best_n" ] || [ "$n" -lt "$best_n" ]; then best="$delta"; best_n="$n"; fi
  done
  echo "    .claude/${rel}: the text above the marker is no version of the shared file"
  if [ -z "$best_n" ]; then echo "      (no earlier version of the shared file could be read)"; return 0; fi
  # Compared with the version that is closest to it.
  printf '%s\n' "$best" | sed -n 's/^> \{0,1\}/      would be lost: /p'
  printf '%s\n' "$best" | sed -n 's/^< \{0,1\}/      left out here, would come back: /p'
  return 0
}

# Merge one shared file into a target repo copy:
#   result = shared content up to and including the marker line,
#            with the target's own `description:` frontmatter line kept,
#            followed by the target's content below its own marker.
merge_file() {
  local shared="$1" target="$2"
  if [ ! -f "$target" ]; then
    mkdir -p "$(dirname "$target")"
    cp "$shared" "$target"
    return
  fi
  # Safety for the one-time rollout: existing repo files predate the marker convention.
  # Never replace them with the generic skeleton — skip until the controlled per-repo
  # standardization PR inserts the marker. After that, future runs merge safely.
  if ! grep -Fq -- "$MARKER" "$target"; then
    echo "    WARN: skipping ${target} (no repo-specific marker; migrate manually first)" >&2
    return
  fi
  local tmp="${target}.syncmerge"
  awk -v marker="$MARKER" '{print} index($0, marker){exit}' "$shared" > "$tmp"
  local desc
  desc="$(grep -m1 '^description:' "$target" || true)"
  if [ -n "$desc" ]; then
    awk -v d="$desc" '!done && /^description:/{print d; done=1; next} {print}' \
      "$tmp" > "${tmp}.2" && mv "${tmp}.2" "$tmp"
  fi
  awk -v marker="$MARKER" 'found{print} index($0, marker){found=1}' "$target" >> "$tmp"
  mv "$tmp" "$target"
}

TARGETS=()
while [ "$#" -gt 0 ]; do
  case "$1" in
    --replace-own-text)
      [ "$#" -ge 2 ] || { echo "--replace-own-text needs the name of a repo" >&2; exit 2; }
      repo_prefix "$2" >/dev/null
      REPLACE_OWN_TEXT="${REPLACE_OWN_TEXT}$2 "
      shift ;;
    -*) echo "unknown option: $1" >&2; exit 2 ;;
    *) TARGETS+=("$1") ;;
  esac
  shift
done
if [ "${#TARGETS[@]}" -eq 0 ]; then
  TARGETS=(MediaRefinery Uploadarr Memberarr HomeAssistant MikroTik_Systems Proxmox_Systems StackHull)
fi
for NAME in $REPLACE_OWN_TEXT; do
  case " ${TARGETS[*]} " in
    *" ${NAME} "*) ;;
    *) echo "--replace-own-text ${NAME}: this repo is not among those to sync" >&2; exit 2 ;;
  esac
done

assert_shared_is_merged

STAMP="$(date -u +%Y%m%d)"
FAILURES=()

for NAME in "${TARGETS[@]}"; do
  PREFIX="$(repo_prefix "$NAME")"
  BASE="$(repo_base "$NAME")"
  REPO="AutomationNexus/${NAME}"
  BRANCH="${PREFIX}-sync-shared-claude-${STAMP}"
  echo "==> ${REPO}"

  CLONE_DIR="${WORK_DIR}/${NAME}"
  if ! gh repo clone "$REPO" "$CLONE_DIR" -- --quiet; then
    echo "    FAILED: could not clone ${REPO}" >&2
    FAILURES+=("$NAME")
    continue
  fi

  (
    cd "$CLONE_DIR"
    # App repos keep .claude/ on dev (dev-only convention) -- never use the clone
    # default. Resume the same-day remote sync branch if it already
    # exists; otherwise branch from origin/<base>.
    if git show-ref --verify --quiet "refs/remotes/origin/${BRANCH}"; then
      git checkout -q -b "$BRANCH" "origin/${BRANCH}"
    else
      git checkout -q -b "$BRANCH" "origin/${BASE}"
    fi

    # Look at every file before the first one is changed.
    OWN_TEXT=0
    for rel in "${SHARED_FILES[@]}"; do
      if own_text_above_marker "$rel" ".claude/${rel}" >&2; then OWN_TEXT=1; fi
    done
    if [ "$OWN_TEXT" -eq 1 ]; then
      case "$REPLACE_OWN_TEXT" in
        *" ${NAME} "*) echo "    replacing this text, as asked for with --replace-own-text ${NAME}" >&2 ;;
        *)
          echo "    STOPPED: nothing was changed in ${REPO}. Move these lines below the marker there, or run" >&2
          echo "    this again with --replace-own-text ${NAME} to give them up." >&2
          exit 1 ;;
      esac
    fi

    for rel in "${SHARED_FILES[@]}"; do
      merge_file "${SHARED_CLAUDE}/${rel}" ".claude/${rel}"
    done
    # Staged diff, not working-tree status: avoids Windows CRLF false positives
    # (on Windows core.autocrlf turns LF files into CRLF on checkout, so unchanged
    # files still show as modified in working-tree status).
    git add -A -- .claude
    if git diff --cached --quiet; then
      echo "    already in sync"
    else
      # The shared auto-merge only accepts GitHub noreply identities; use the owner's.
      git -c user.name=ghostkernel-core \
          -c user.email=17075361+ghostkernel-core@users.noreply.github.com \
          commit -q -m "chore: sync shared-core .claude layer from automationnexus/.github templates/_shared"
      git push -q origin "$BRANCH"
      if gh pr list --repo "$REPO" --state open --head "$BRANCH" --json number --jq 'length > 0' | grep -q true; then
        echo "    updated existing PR from ${BRANCH}"
      else
        gh pr create --repo "$REPO" --base "$BASE" --head "$BRANCH" \
          --title "chore: sync shared-core .claude layer" \
          --body "Automated propagation of templates/_shared/.claude (agents: architect, qa-gatekeeper, reviewer, security-auditor; commands: execute, qa, prepush, release) from automationnexus/.github via scripts/sync-shared-claude.sh. Per-repo description lines and content below the repo-specific marker are preserved. Agent and command definitions only; no runtime impact."
        echo "    opened PR from ${BRANCH}"
      fi
    fi
    exit 0
  ) || {
    echo "    FAILED: ${REPO}" >&2
    FAILURES+=("$NAME")
    continue
  }
done

if [ "${#FAILURES[@]}" -gt 0 ]; then
  echo "==> Completed with failures: ${FAILURES[*]}" >&2
  exit 1
fi
echo "==> Done."
exit 0
