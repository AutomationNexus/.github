#!/usr/bin/env bash
# Wire a freshly-created AutomationNexus repo: branches, default branch, secrets, protection.
# The template copies files; this does everything templates cannot.
#
# Usage:
#   CI_BOT_APP_ID=4168350 \
#   CI_BOT_APP_PRIVATE_KEY_PATH=/path/to/ci-bot.private-key.pem \
#   [PYPI_API_TOKEN=pypi-...] \
#   scripts/bootstrap-repo.sh <owner/repo> <A|B|C|D|E> <public|private>
#
# Requires: gh (authenticated with repo + admin scopes), jq.
set -euo pipefail

REPO="${1:?owner/repo required}"
GROUP="${2:?group A|B|C|D|E required}"
VIS="${3:?public|private required}"

RULESET_DIR="$(cd "$(dirname "$0")/../rulesets" && pwd)"

echo "==> Bootstrapping ${REPO} (group ${GROUP}, ${VIS})"

# 1) CI-Bot App secrets (every repo)
: "${CI_BOT_APP_ID:?set CI_BOT_APP_ID}"
: "${CI_BOT_APP_PRIVATE_KEY_PATH:?set CI_BOT_APP_PRIVATE_KEY_PATH}"
gh secret set CI_BOT_APP_ID --repo "$REPO" --body "$CI_BOT_APP_ID"
gh secret set CI_BOT_APP_PRIVATE_KEY --repo "$REPO" < "$CI_BOT_APP_PRIVATE_KEY_PATH"
echo "    set CI-Bot App secrets"

# 2) PyPI token (group B only)
if [ "$GROUP" = "B" ]; then
  : "${PYPI_API_TOKEN:?group B needs PYPI_API_TOKEN}"
  gh secret set PYPI_API_TOKEN --repo "$REPO" --body "$PYPI_API_TOKEN"
  echo "    set PYPI_API_TOKEN"
fi

# 2b) Public repo: GitHub-hosted runners instead of ARC. The org's self-hosted runner
#     group refuses public repos (allows_public_repositories=false), so a wrapper left on
#     the template's ARC labels queues with no runner at all. Rewrite every wrapper on the
#     base branch to ["ubuntu-24.04"] (and a direct runs-on array), and switch
#     auto-revert off (that job mints a CI-Bot token and stays on ARC; public repos rely
#     on the rulesets). Governance exception public-repo-ci-github-hosted in
#     governance/registry.yml. Runs before dev is created, so dev inherits the rewrite.
if [ "$VIS" = "public" ]; then
  base=$(gh api "repos/${REPO}" --jq '.default_branch')
  for path in $(gh api "repos/${REPO}/contents/.github/workflows?ref=${base}" --jq '.[] | select(.type == "file" and (.name | endswith(".yml"))) | .path'); do
    file=$(gh api "repos/${REPO}/contents/${path}?ref=${base}")
    sha=$(printf '%s' "$file" | jq -r '.sha')
    old=$(printf '%s' "$file" | jq -r '.content' | tr -d '\n' | base64 -d)
    new=$(printf '%s\n' "$old" | sed -e 's/\["linux","x64","k3s","ubuntu-latest"\]/["ubuntu-24.04"]/g' -e 's/\["linux", "x64", "k3s", "ubuntu-latest"\]/["ubuntu-24.04"]/g' -e 's/^      auto-revert: true$/      auto-revert: false/')
    if [ "$new" != "$old" ]; then
      gh api -X PUT "repos/${REPO}/contents/${path}" \
        -f message="chore(ci): public repo runs on GitHub-hosted runners (ubuntu-24.04)" \
        -f content="$(printf '%s\n' "$new" | base64 | tr -d '\n')" \
        -f sha="$sha" -f branch="$base" >/dev/null
      echo "    hosted runners (ubuntu-24.04): ${path}"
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
  echo "    NOTE: ensure ci.yml has 'auto-revert: true' for this repo."
fi

echo "==> Done. The CI-Bot App is installed org-wide ('All repositories'), so no per-repo App install is needed."
echo "    Add source code, replace REPLACE_ME placeholders, then open a PR into dev."
