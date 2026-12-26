#!/usr/bin/env bash
# Wire a new AutomationNexus repo in one step: scaffold the starter bundle from
# templates/, branches, default branch, secrets, protection.
#
# There are no live template-* repos any more: for an EMPTY repo (no commits, e.g.
# `gh repo create AutomationNexus/<name> --private`) this composes templates/_shared/
# plus the group's overlay with scripts/compose-template.sh and pushes that as the
# first commit on main, then does the wiring. A repo that already has commits is only
# wired (the scaffold step is skipped).
#
# Usage:
#   CI_BOT_APP_ID=4168350 \
#   CI_BOT_APP_PRIVATE_KEY_PATH=/path/to/ci-bot.private-key.pem \
#   [PYPI_API_TOKEN=pypi-...] \
#   scripts/bootstrap-repo.sh <owner/repo> <A|B|C|D|E> <public|private>
#
# Requires: gh (authenticated with repo + admin scopes), git, jq.
set -euo pipefail

REPO="${1:?owner/repo required}"
GROUP="${2:?group A|B|C|D|E required}"
VIS="${3:?public|private required}"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
RULESET_DIR="$(cd "${SCRIPT_DIR}/../rulesets" && pwd)"

# Everything this run needs, before the first change: a repo that is scaffolded and then
# has no secrets is half wired, and its first workflow runs fail.
case "$GROUP" in
  A|B|C|D|E) ;;
  *) echo "The group must be A, B, C, D or E, not: ${GROUP}" >&2; exit 1 ;;
esac
case "$VIS" in
  public|private) ;;
  *) echo "The visibility must be public or private, not: ${VIS}" >&2; exit 1 ;;
esac
: "${CI_BOT_APP_ID:?set CI_BOT_APP_ID}"
: "${CI_BOT_APP_PRIVATE_KEY_PATH:?set CI_BOT_APP_PRIVATE_KEY_PATH}"
if [ ! -r "$CI_BOT_APP_PRIVATE_KEY_PATH" ]; then
  echo "CI_BOT_APP_PRIVATE_KEY_PATH is not a readable file: ${CI_BOT_APP_PRIVATE_KEY_PATH}" >&2
  exit 1
fi
if [ "$GROUP" = "B" ]; then : "${PYPI_API_TOKEN:?group B needs PYPI_API_TOKEN}"; fi

echo "==> Bootstrapping ${REPO} (group ${GROUP}, ${VIS})"

# 1) Secrets, before the first commit starts a workflow: the CI-Bot App (every repo) and
#    the PyPI token (group B only).
gh secret set CI_BOT_APP_ID --repo "$REPO" --body "$CI_BOT_APP_ID"
gh secret set CI_BOT_APP_PRIVATE_KEY --repo "$REPO" < "$CI_BOT_APP_PRIVATE_KEY_PATH"
echo "    set CI-Bot App secrets"
if [ "$GROUP" = "B" ]; then
  gh secret set PYPI_API_TOKEN --repo "$REPO" --body "$PYPI_API_TOKEN"
  echo "    set PYPI_API_TOKEN"
fi

# 2) Scaffold the starter bundle when the repo is still empty (no commits yet).
#    compose-template.sh applies the same composition the canonical bundles are tested
#    in (templates/_shared base layer + templates/<group> overlay, group wins).
#    The first commit goes to main so the steps below (public runner rewrite on the
#    base branch, dev branch from main) build on it. An existing repo keeps its files.
if ! gh api "repos/${REPO}/commits?per_page=1" --jq '.[0].sha' 2>/dev/null | grep -q .; then
  SCAFFOLD_DIR="$(mktemp -d)/repo"
  # `|| true`: on Windows a git subprocess can hold a handle in $SCAFFOLD_DIR briefly.
  trap 'rm -rf "$(dirname "$SCAFFOLD_DIR")" 2>/dev/null || true' EXIT
  gh repo clone "$REPO" "$SCAFFOLD_DIR" -- --quiet
  bash "${SCRIPT_DIR}/compose-template.sh" "$GROUP" "$SCAFFOLD_DIR"
  (
    cd "$SCAFFOLD_DIR"
    git symbolic-ref HEAD refs/heads/main
    git add -A
    git commit -q -m "chore: scaffold from automationnexus/.github templates (group ${GROUP})"
    git push -q origin main
  )
  echo "    scaffolded starter bundle (group ${GROUP}) onto main"
else
  echo "    repo already has commits -- skipping bundle scaffold"
fi

# 2b) Public repo: GitHub-hosted runners instead of ARC. The org's self-hosted runner
#     group refuses public repos (allows_public_repositories=false), so a wrapper left on
#     the template's ARC labels queues with no runner at all. Rewrite every wrapper on the
#     base branch to ["ubuntu-24.04"] (and a direct runs-on array), and switch
#     auto-revert off (that job mints a CI-Bot token and stays on ARC; public repos rely
#     on the rulesets). GitHub also blocks the pull_request_target trigger in public
#     repos, so it goes out wherever workflow_run is there to do its work.
#     Governance exception public-repo-ci-github-hosted in
#     governance/registry.yml. Runs before dev is created, so dev inherits the rewrite.
if [ "$VIS" = "public" ]; then
  base=$(gh api "repos/${REPO}" --jq '.default_branch')
  for path in $(gh api "repos/${REPO}/contents/.github/workflows?ref=${base}" --jq '.[] | select(.type == "file" and (.name | endswith(".yml"))) | .path'); do
    file=$(gh api "repos/${REPO}/contents/${path}?ref=${base}")
    # \r: jq on Windows (Git Bash) ends its lines with CR LF.
    sha=$(printf '%s' "$file" | jq -r '.sha' | tr -d '\r')
    old=$(printf '%s' "$file" | jq -r '.content' | tr -d '\r\n' | base64 -d)
    new=$(printf '%s\n' "$old" | sed -e 's/\["linux","x64","k3s","ubuntu-latest"\]/["ubuntu-24.04"]/g' -e 's/\["linux", "x64", "k3s", "ubuntu-latest"\]/["ubuntu-24.04"]/g' -e 's/^      auto-revert: true$/      auto-revert: false/')
    if grep -q '^  workflow_run:' <<<"$new"; then
      # Drop the key and everything indented under it, up to the next key.
      new=$(awk '/^  pull_request_target:/ {skip = 1; next} skip && /^ ? ?[^ ]/ {skip = 0} !skip' <<<"$new")
    fi
    if [ "$new" != "$old" ]; then
      gh api -X PUT "repos/${REPO}/contents/${path}" \
        -f message="chore(ci): workflow settings for a public repo" \
        -f content="$(printf '%s\n' "$new" | base64 | tr -d '\n')" \
        -f sha="$sha" -f branch="$base" >/dev/null
      echo "    settings for a public repo: ${path}"
    fi
  done
fi

# 3) dev branch (skip for group D / main-only). Default branch is dev for every group
#    EXCEPT C: Home Assistant's add-on-repository feature clones a repo's default branch
#    with no way for a user to pin a ref, so Group C's in-repo HA add-on folder(s) require
#    default = main (see templates/C-docker-ha-addon/README.md, "Why one repo, not two").
#    Setting default = dev on a Group C repo silently ships stale/wrong add-on metadata to
#    every HA instance that adds the repo (found live on a group-C repo — dev's copy of the
#    in-repo add-on folder had gone stale because that copy is only ever written to main,
#    never to dev).
if [ "$GROUP" != "D" ]; then
  main_sha=$(gh api "repos/${REPO}/git/refs/heads/main" --jq '.object.sha')
  if ! gh api "repos/${REPO}/git/refs/heads/dev" >/dev/null 2>&1; then
    gh api -X POST "repos/${REPO}/git/refs" -f ref="refs/heads/dev" -f sha="$main_sha" >/dev/null
    echo "    created dev branch"
  fi
  if [ "$GROUP" = "C" ]; then
    gh api -X PATCH "repos/${REPO}" -f default_branch=main >/dev/null
    echo "    default branch = main (Group C: HA add-on store reads the default branch)"
  else
    gh api -X PATCH "repos/${REPO}" -f default_branch=dev >/dev/null
    echo "    default branch = dev"
  fi
fi

# 4) Normalize the native "Allow auto-merge" setting to off (all repos, any visibility).
#    It is unused: every PR is merged by auto-merge.yml's CI-Bot App doing an immediate
#    `gh pr merge` after checks go green, not GitHub's native auto-merge queue. On the
#    org's GitHub Free plan the native flag can only be ENABLED on public repos anyway
#    (private-repo auto-merge needs a paid plan), so it could never be turned on
#    uniformly org-wide — off-and-unmanaged is the normalized state (#35). Disabling it
#    works regardless of visibility/plan.
gh api -X PATCH "repos/${REPO}" -f allow_auto_merge=false >/dev/null
echo "    allow_auto_merge = false (unused; auto-merge.yml/CI-Bot is the real merge path)"

# 5) Protection — public repos get rulesets; private rely on guards + auto-revert
if [ "$VIS" = "public" ]; then
  gh api "repos/${REPO}/rulesets" -X POST --input "${RULESET_DIR}/protect-main.json" >/dev/null
  echo "    applied protect-main ruleset"
  if [ "$GROUP" != "D" ]; then
    gh api "repos/${REPO}/rulesets" -X POST --input "${RULESET_DIR}/protect-dev.json" >/dev/null
    echo "    applied protect-dev ruleset"
  fi
else
  echo "    private repo: skipping rulesets (Free plan) — guards + auto-revert apply."
fi

echo "==> Done. The CI-Bot App is installed org-wide ('All repositories'), so no per-repo App install is needed."
echo "    Add source code, replace REPLACE_ME placeholders, then open a PR into dev."
