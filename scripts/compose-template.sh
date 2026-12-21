#!/usr/bin/env bash
# Compose one group's canonical starter bundle into a directory:
#   templates/_shared/ (base layer, every group) + templates/<group>/ (group overlay,
#   which wins on same-path conflicts).
# This is the composition scripts/bootstrap-repo.sh scaffolds a new empty repo with.
# There are no live template-* repos: the bundles under templates/ are the one
# canonical source, and tests/test_templates.py checks them on every .github PR.
#
# Usage: scripts/compose-template.sh <A|B|C|D|E> <destination-dir>
#   The destination is created if missing; files are copied/overwritten into it.
#   For a repo that already exists, compose into a scratch dir and copy/commit by PR.
set -euo pipefail

GROUP="${1:?group A|B|C|D|E required}"
DEST="${2:?destination directory required}"

TEMPLATES_DIR="$(cd "$(dirname "$0")/../templates" && pwd)"
SHARED="${TEMPLATES_DIR}/_shared"

group_dir() {
  case "$1" in
    A) echo "A-python-docker" ;;
    B) echo "B-python-pypi" ;;
    C) echo "C-docker-ha-addon" ;;
    D) echo "D-infra-main-only" ;;
    E) echo "E-ha-config" ;;
    *) echo "unknown group: $1" >&2; exit 1 ;;
  esac
}
DIR_NAME="$(group_dir "$GROUP")"
SRC="${TEMPLATES_DIR}/${DIR_NAME}"
[ -d "$SRC" ] || { echo "missing bundle directory: ${SRC}" >&2; exit 1; }
mkdir -p "$DEST"

# Copy a file if it exists at $1, to destination $2 (creating parent dirs).
copy_file() {
  local src="$1" dest="$2"
  if [ -f "$src" ]; then
    mkdir -p "$(dirname "$dest")"
    cp "$src" "$dest"
  fi
}

# Copy a directory's contents if it exists at $1, into destination $2.
copy_dir() {
  local src="$1" dest="$2"
  if [ -d "$src" ]; then
    mkdir -p "$dest"
    cp -r "${src}/." "${dest}/"
  fi
}

# ---- 1. _shared/ base layer (every group gets this) ----
copy_file "${SHARED}/gitignore" "${DEST}/.gitignore"
copy_dir  "${SHARED}/githooks" "${DEST}/.githooks"
copy_dir  "${SHARED}/tools" "${DEST}/tools"
copy_file "${SHARED}/dev-only-paths" "${DEST}/.github/dev-only-paths"
# Auto-merge caller: _shared's default (main-only unset/false, dev+main) is the base
# every group inherits. A group that needs a different caller (e.g. D's main-only:true
# override) ships its own copy under templates/<group>/.github/workflows/auto-merge.yml,
# which the group overlay step below copies on top of this one, same-path -- group wins.
copy_file "${SHARED}/.github/workflows/auto-merge.yml" "${DEST}/.github/workflows/auto-merge.yml"
# Claude Code seed: generic settings.json baseline for every group. Each group's own
# real CLAUDE.md + .claude/agents/commands are copied below in the group overlay step
# (CLAUDE.md.template in _shared/ is reference-only, not copied as a live file).
copy_file "${SHARED}/.claude/settings.json.template" "${DEST}/.claude/settings.json"
# Shared-core Claude team (agents + commands) for full-team groups. Group D has an
# intentional qa-gatekeeper-only policy and deliberately does NOT get the shared core.
if [ "$GROUP" != "D" ]; then
  copy_dir "${SHARED}/.claude/agents" "${DEST}/.claude/agents"
  copy_dir "${SHARED}/.claude/commands" "${DEST}/.claude/commands"
fi

# ---- 2. group-specific overlay (canonical starter bundle, wins on conflicts) ----
copy_dir  "${SRC}/.github" "${DEST}/.github"
copy_file "${SRC}/README.md" "${DEST}/README.md"
copy_file "${SRC}/CLAUDE.md" "${DEST}/CLAUDE.md"
copy_dir  "${SRC}/.claude" "${DEST}/.claude"
copy_dir  "${SRC}/tools" "${DEST}/tools"
copy_file "${SRC}/pyproject.toml" "${DEST}/pyproject.toml"
copy_file "${SRC}/Dockerfile" "${DEST}/Dockerfile"
copy_file "${SRC}/.dockerignore" "${DEST}/.dockerignore"
copy_dir  "${SRC}/src" "${DEST}/src"
copy_dir  "${SRC}/tests" "${DEST}/tests"
copy_file "${SRC}/mkdocs.yml" "${DEST}/mkdocs.yml"
copy_dir  "${SRC}/docs" "${DEST}/docs"
copy_file "${SRC}/configuration.yaml" "${DEST}/configuration.yaml"
copy_file "${SRC}/automations.yaml" "${DEST}/automations.yaml"
copy_file "${SRC}/scripts.yaml" "${DEST}/scripts.yaml"
copy_file "${SRC}/scenes.yaml" "${DEST}/scenes.yaml"
copy_file "${SRC}/secrets.yaml.example" "${DEST}/secrets.yaml.example"
copy_file "${SRC}/.yamllint.yml" "${DEST}/.yamllint.yml"

find "${DEST}" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
find "${DEST}" -name "*.egg-info" -type d -exec rm -rf {} + 2>/dev/null || true

echo "==> Composed group ${GROUP} (${DIR_NAME}) into ${DEST}"
