#!/usr/bin/env python3
"""Validate governance/registry.yml: structure, cross-references, and .claude discovery.

Hand-rolled checks below are authoritative. governance/schema.json is validated too when
the optional `jsonschema` package happens to be installed, but this repo has no dependency
management of its own and cannot assume it is present -- do not make it a hard requirement.

Usage:
    python scripts/validate-governance.py [--live] [--workspace-root PATH]

The workspace root (--workspace-root) is found from the `.an-workspace-root` marker file in an
ancestor of this clone, falling back to the parent of this clone. A domain folder (platform,
cognitivesystems, apps) is never accepted as the root, and neither is a directory
whose parent holds the marker (exit 2). A sibling repo is looked up at <root>/<domain>/<name>
(target layout, tried first) or <root>/<name> (flat layout) -- whichever holds the clone.

Always runs (no live GitHub calls): registry schema/cross-reference checks, agent/command
file discovery vs registration, mutation-class-vs-tool-grant checks, sibling repo-core team
presence, and the .claude/settings.json deny list of each full-core/meta-core repo, of the
workspace root and of every domain desk against the
templates/_shared/.claude/settings.json.template baseline.

--live additionally queries GitHub (read-only) for: default branch, repos missing from the
registry, repo security settings (secret scanning/push protection/Dependabot) and branch
protection -- a ruleset or classic protection -- of public repos (GitHub Free has neither on
private repos), human teams against their registry state, CODEOWNERS (team slugs, the errors
GitHub itself reports, owner teams without write access), label-API reachability, and org
Projects v2. What could not be asked (no network, no gh, missing scope) is a WARN that says
"not checked"; it is never reported as a passed or a failed check.

Exit code is nonzero if any ERROR-level finding was reported. WARN-level findings (mostly
needs-verification/permission-limited/missing-sibling-clone cases) are reported but do not
fail the run.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError as exc:  # pragma: no cover - environment guard, not a logic path
    print("PyYAML is required: pip install pyyaml", file=sys.stderr)
    raise SystemExit(1) from exc

try:
    import jsonschema  # type: ignore
except ImportError:
    jsonschema = None  # type: ignore[assignment]

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
GOVERNANCE_DIR = REPO_ROOT / "governance"
REGISTRY_PATH = GOVERNANCE_DIR / "registry.yml"
SCHEMA_PATH = GOVERNANCE_DIR / "schema.json"
ORGANOGRAM_PATH = GOVERNANCE_DIR / "organogram.md"

# Workspace layout. The root holds clones either flat (<root>/<repo>) or grouped by domain
# (<root>/<domain>/<repo>); the move happens one repo at a time, so both must resolve. Keep
# DOMAIN_DIRS identical to DOMAIN_DIRS in scripts/clean-workspace.sh.
ROOT_MARKER = ".an-workspace-root"
DOMAIN_DIRS = ("platform", "cognitivesystems", "apps")
DOMAIN_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")

VERIFICATION_STATES = {"active", "desired", "exception", "needs-verification", "permission-limited"}
AUTHORITY_CLASSES = {"read-only", "repo-write", "cross-repo-write", "admin-state", "human-confirmation-required"}
MUTATING_TOOLS = {"Edit", "Write", "NotebookEdit"}
RISK_TRACKS = {"A", "B", "C", "D"}

FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?\n)---\s*\n?", re.DOTALL)


class Report:
    def __init__(self) -> None:
        self.findings: list[tuple[str, str, str]] = []  # (level, area, message)

    def error(self, area: str, message: str) -> None:
        self.findings.append(("ERROR", area, message))

    def warn(self, area: str, message: str) -> None:
        self.findings.append(("WARN", area, message))

    @property
    def has_errors(self) -> bool:
        return any(level == "ERROR" for level, _, _ in self.findings)

    def render(self) -> str:
        if not self.findings:
            return "No findings. Registry and discovered .claude files are consistent."
        lines = []
        for level, area, message in self.findings:
            lines.append(f"[{level}] {area}: {message}")
        errors = sum(1 for level, _, _ in self.findings if level == "ERROR")
        warns = sum(1 for level, _, _ in self.findings if level == "WARN")
        lines.append(f"\n{errors} error(s), {warns} warning(s).")
        return "\n".join(lines)


def load_yaml(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def parse_frontmatter(path: Path) -> dict[str, Any] | None:
    text = path.read_text(encoding="utf-8")
    match = FRONTMATTER_RE.match(text)
    if not match:
        return None
    try:
        data = yaml.safe_load(match.group(1))
    except yaml.YAMLError:
        return None
    return data if isinstance(data, dict) else None


def parse_tools(frontmatter: dict[str, Any]) -> set[str]:
    raw = frontmatter.get("tools", "")
    if isinstance(raw, list):
        return {str(t).strip() for t in raw}
    return {t.strip() for t in str(raw).split(",") if t.strip()}


# ---------------------------------------------------------------------------
# Schema validation (best-effort)
# ---------------------------------------------------------------------------

def validate_schema(registry: Any, report: Report) -> None:
    if jsonschema is None:
        report.warn("schema", "jsonschema package not installed -- skipped; hand-rolled checks below are authoritative")
        return
    schema = load_json(SCHEMA_PATH)
    validator = jsonschema.Draft202012Validator(schema)
    for error in sorted(validator.iter_errors(registry), key=lambda e: list(e.path)):
        path = "/".join(str(p) for p in error.path) or "<root>"
        report.error("schema", f"{path}: {error.message}")


# ---------------------------------------------------------------------------
# Structural / cross-reference checks (authoritative regardless of jsonschema)
# ---------------------------------------------------------------------------

def require_keys(obj: dict[str, Any], keys: list[str], area: str, label: str, report: Report) -> None:
    for key in keys:
        if key not in obj:
            report.error(area, f"{label} missing required key '{key}'")


def is_one_of(value: Any, allowed: Any) -> bool:
    """Membership test that tolerates YAML values that are not hashable.

    `value in <set|dict>` raises TypeError when `value` is a list or mapping
    (for example `owning_team: [a, b]`). Every registry value checked against
    a set of identifiers is a string, so anything else is simply "not one of"
    and gets reported as a validation error rather than crashing the run.
    """
    return isinstance(value, str) and value in allowed


def check_top_level(registry: Any, report: Report) -> None:
    if not isinstance(registry, dict):
        report.error("registry", "root of registry.yml must be a mapping")
        raise SystemExit(2)
    required = [
        "schema_version", "human_teams", "domains", "org_agents", "org_commands",
        "repo_core_team", "repo_core_commands", "repositories",
        "authority_classes", "exceptions",
    ]
    require_keys(registry, required, "registry", "registry.yml", report)
    if registry.get("schema_version") != 1:
        report.error("registry", f"schema_version must be 1, got {registry.get('schema_version')!r}")


def check_human_teams(registry: Any, report: Report) -> set[str]:
    slugs: set[str] = set()
    for team in registry.get("human_teams", []):
        require_keys(team, ["slug", "purpose", "default_repo_permission", "state"], "human_teams", str(team.get("slug", "<unnamed>")), report)
        slug = team.get("slug")
        if slug in slugs:
            report.error("human_teams", f"duplicate slug '{slug}'")
        elif slug:
            slugs.add(slug)
        if team.get("state") not in VERIFICATION_STATES:
            report.error("human_teams", f"{slug}: invalid state '{team.get('state')}'")
    return slugs


def check_org_agents(registry: Any, report: Report) -> dict[str, dict[str, Any]]:
    agents: dict[str, dict[str, Any]] = {}
    for agent in registry.get("org_agents", []):
        name = agent.get("name")
        require_keys(
            agent,
            ["name", "model", "rank", "role", "decision_rights", "mutation_class", "escalation_target", "parent"],
            "org_agents", str(name or "<unnamed>"), report,
        )
        if name in agents:
            report.error("org_agents", f"duplicate name '{name}'")
        elif name:
            agents[name] = agent
        if agent.get("mutation_class") not in AUTHORITY_CLASSES:
            report.error("org_agents", f"{name}: invalid mutation_class '{agent.get('mutation_class')}'")
        if agent.get("rank") not in {"org-lead", "org-operational"}:
            report.error("org_agents", f"{name}: invalid rank '{agent.get('rank')}'")

    # Escalation chains must terminate at "human" with no cycles.
    for name, agent in agents.items():
        seen = {name}
        current = agent.get("escalation_target")
        depth = 0
        while current != "human":
            depth += 1
            if depth > 10:
                report.error("org_agents", f"{name}: escalation chain did not terminate within 10 hops")
                break
            if current in seen:
                report.error("org_agents", f"{name}: escalation chain cycles back to '{current}'")
                break
            if current not in agents:
                report.error("org_agents", f"{name}: escalation_target '{current}' is not 'human' and not a known org agent")
                break
            seen.add(current)
            current = agents[current].get("escalation_target")

    # parent, when set, must name a known org agent.
    for name, agent in agents.items():
        parent = agent.get("parent")
        if parent is not None and parent not in agents:
            report.error("org_agents", f"{name}: parent '{parent}' is not a known org agent")

    return agents


def check_org_commands(registry: Any, org_agents: dict[str, Any], report: Report) -> set[str]:
    names: set[str] = set()
    for command in registry.get("org_commands", []):
        name = command.get("name")
        require_keys(command, ["name", "owner", "confirmation_class", "entry_conditions", "outputs"], "org_commands", str(name or "<unnamed>"), report)
        if name in names:
            report.error("org_commands", f"duplicate name '{name}'")
        elif name:
            names.add(name)
        if command.get("owner") not in org_agents:
            report.error("org_commands", f"{name}: owner '{command.get('owner')}' is not a known org agent")
        if command.get("confirmation_class") not in AUTHORITY_CLASSES:
            report.error("org_commands", f"{name}: invalid confirmation_class '{command.get('confirmation_class')}'")
    return names


def check_repo_core_team(registry: Any, report: Report) -> dict[str, dict[str, Any]]:
    team: dict[str, dict[str, Any]] = {}
    expected = {"architect", "qa-gatekeeper", "reviewer", "security-auditor"}
    for role in registry.get("repo_core_team", []):
        name = role.get("name")
        require_keys(role, ["name", "model", "decision_rights", "mutation_class"], "repo_core_team", str(name or "<unnamed>"), report)
        if name:
            team[name] = role
        if role.get("mutation_class") not in AUTHORITY_CLASSES:
            report.error("repo_core_team", f"{name}: invalid mutation_class '{role.get('mutation_class')}'")
    missing = expected - team.keys()
    if missing:
        report.error("repo_core_team", f"missing expected core role(s): {sorted(missing)}")
    return team


def check_repo_core_commands(registry: Any, repo_core_team: dict[str, Any], report: Report) -> set[str]:
    names: set[str] = set()
    # "main-session" is a documented sentinel (workspace/CLAUDE.md, templates/_shared/CLAUDE.md.template,
    # execute.md/release.md): /execute and /release are orchestrated by the main repo session across
    # multiple core roles depending on risk track, not owned by any single repo_core_team member.
    valid_owners = set(repo_core_team) | {"main-session"}
    for command in registry.get("repo_core_commands", []):
        name = command.get("name")
        require_keys(command, ["name", "owner", "confirmation_class", "entry_conditions", "outputs"], "repo_core_commands", str(name or "<unnamed>"), report)
        if name:
            names.add(name)
        if command.get("owner") not in valid_owners:
            report.error("repo_core_commands", f"{name}: owner '{command.get('owner')}' is not a known repo-core role or 'main-session'")
        if command.get("confirmation_class") not in AUTHORITY_CLASSES:
            report.error("repo_core_commands", f"{name}: invalid confirmation_class '{command.get('confirmation_class')}'")
        if "risk_tracks" in command:
            tracks = command.get("risk_tracks")
            if not isinstance(tracks, list) or not tracks:
                report.error("repo_core_commands", f"{name}: risk_tracks must be a non-empty list when present")
                continue
            invalid = [t for t in tracks if t not in RISK_TRACKS]
            if invalid:
                report.error("repo_core_commands", f"{name}: risk_tracks contains invalid entry(s) {invalid}, expected a subset of {sorted(RISK_TRACKS)}")
            if len(set(tracks)) != len(tracks):
                report.error("repo_core_commands", f"{name}: risk_tracks has duplicate entries {tracks}")
    return names


def check_authority_classes(registry: Any, report: Report) -> None:
    declared = registry.get("authority_classes", [])
    if set(declared) != AUTHORITY_CLASSES:
        report.error("authority_classes", f"expected exactly {sorted(AUTHORITY_CLASSES)}, got {sorted(declared)}")


def check_repositories(registry: Any, human_teams: set[str], report: Report) -> dict[str, dict[str, Any]]:
    repos: dict[str, dict[str, Any]] = {}
    for repo in registry.get("repositories", []):
        name = repo.get("repo")
        if name is not None and not isinstance(name, str):
            report.error("repositories", f"repo name {name!r} must be a string")
            name = None
        require_keys(
            repo,
            ["repo", "class", "default_branch", "branch_flow", "team_policy", "dev_only_files", "sync_role", "domain", "owning_team", "state"],
            "repositories", str(name or "<unnamed>"), report,
        )
        if name in repos:
            report.error("repositories", f"duplicate repo '{name}'")
        elif name:
            repos[name] = repo
        if not is_one_of(repo.get("state"), VERIFICATION_STATES):
            report.error("repositories", f"{name}: invalid state '{repo.get('state')}'")
        if not is_one_of(repo.get("class"), {"meta", "full", "config-only", "minimal"}):
            report.error("repositories", f"{name}: invalid class '{repo.get('class')}'")
        if not is_one_of(repo.get("team_policy"), {"meta-core", "full-core", "minimal", "stub"}):
            report.error("repositories", f"{name}: invalid team_policy '{repo.get('team_policy')}'")
        if not is_one_of(repo.get("sync_role"), {"canonical-source", "consumer", "excluded"}):
            report.error("repositories", f"{name}: invalid sync_role '{repo.get('sync_role')}'")
        if not is_one_of(repo.get("owning_team"), human_teams):
            report.error("repositories", f"{name}: owning_team '{repo.get('owning_team')}' is not a known human team")
        if repo.get("state") == "exception" and not repo.get("exception"):
            report.error("repositories", f"{name}: state is 'exception' but no 'exception' block is present")
        exception = repo.get("exception")
        if exception:
            require_keys(exception, ["rationale", "owner", "review_trigger"], "repositories", f"{name}.exception", report)
        if repo.get("class") == "full" and not repo.get("domain_agents") and repo.get("state") != "exception":
            report.error("repositories", f"{name}: class 'full' requires at least one domain agent; domain_agents is empty and no exception is registered")
    return repos


def check_exceptions(registry: Any, human_teams: set[str], report: Report) -> None:
    ids: set[str] = set()
    for exc in registry.get("exceptions", []):
        exc_id = exc.get("id")
        require_keys(exc, ["id", "description", "owner", "review_trigger"], "exceptions", str(exc_id or "<unnamed>"), report)
        if exc_id is not None and not isinstance(exc_id, str):
            report.error("exceptions", f"id {exc_id!r} must be a string")
        elif exc_id in ids:
            report.error("exceptions", f"duplicate id '{exc_id}'")
        elif exc_id:
            ids.add(exc_id)
        if not is_one_of(exc.get("owner"), human_teams):
            report.error("exceptions", f"{exc_id}: owner '{exc.get('owner')}' is not a known human team")


# ---------------------------------------------------------------------------
# Domains and external dependencies
# ---------------------------------------------------------------------------

DOMAIN_ID_RE = re.compile(r"^[a-z][a-z0-9-]*$")
EXTERNAL_REPO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+$")
DESK_PATH_FMT = "workspace/domains/{id}/"
DESK_MODELS = {"haiku", "sonnet", "opus"}


def check_desk_agents(
    domain_id: str,
    domain: dict[str, Any],
    org_agents: dict[str, Any],
    seen: dict[str, str],
    report: Report,
) -> dict[str, dict[str, Any]]:
    """Validate a domain's optional `desk_agents:` list (agents that load only at that desk).

    Returns name -> entry. Names must be unique across every domain and must not shadow an
    org-tier agent. The file each one names is checked against disk in `main`.
    """
    agents: dict[str, dict[str, Any]] = {}
    raw = domain.get("desk_agents")
    if raw is None:
        return agents
    if not isinstance(raw, list):
        report.error("domains", f"{domain_id}: desk_agents must be a list")
        return agents
    for agent in raw:
        if not isinstance(agent, dict):
            report.error("domains", f"{domain_id}: desk_agents entry {agent!r} must be a mapping")
            continue
        name = agent.get("name")
        label = f"{domain_id}/desk_agents/{name or '<unnamed>'}"
        require_keys(agent, ["name", "model", "role", "mutation_class"], "domains", label, report)
        if not isinstance(name, str) or not name:
            report.error("domains", f"{domain_id}: desk_agents entry has no usable name")
            continue
        if name in org_agents:
            report.error("domains", f"{label}: '{name}' is also an org_agents entry; a desk agent name must not shadow an org agent")
        if name in seen:
            report.error("domains", f"{label}: agent '{name}' is already registered on the {seen[name]} desk")
        else:
            seen[name] = domain_id
            agents[name] = agent
        if agent.get("model") not in DESK_MODELS:
            report.error("domains", f"{label}: invalid model '{agent.get('model')}'")
        if agent.get("mutation_class") not in AUTHORITY_CLASSES:
            report.error("domains", f"{label}: invalid mutation_class '{agent.get('mutation_class')}'")
    return agents


def check_desk_commands(
    domain_id: str,
    domain: dict[str, Any],
    desk_agents: dict[str, dict[str, Any]],
    org_commands: set[str],
    seen: set[str],
    report: Report,
) -> set[str]:
    """Validate a domain's optional `desk_commands:` list. The owner must be one of that
    desk's own agents; a command name may not collide with an org command or another desk's."""
    names: set[str] = set()
    raw = domain.get("desk_commands")
    if raw is None:
        return names
    if not isinstance(raw, list):
        report.error("domains", f"{domain_id}: desk_commands must be a list")
        return names
    for command in raw:
        if not isinstance(command, dict):
            report.error("domains", f"{domain_id}: desk_commands entry {command!r} must be a mapping")
            continue
        name = command.get("name")
        label = f"{domain_id}/desk_commands/{name or '<unnamed>'}"
        require_keys(command, ["name", "owner", "confirmation_class", "entry_conditions", "outputs"], "domains", label, report)
        if not isinstance(name, str) or not re.match(r"^/[a-z-]+$", name):
            report.error("domains", f"{domain_id}: desk_commands entry has an invalid name {name!r}")
            continue
        if name in org_commands:
            report.error("domains", f"{label}: '{name}' is also an org command")
        elif name in seen:
            report.error("domains", f"{label}: command '{name}' is already registered on another desk")
        else:
            seen.add(name)
            names.add(name)
        if command.get("owner") not in desk_agents:
            report.error("domains", f"{label}: owner '{command.get('owner')}' is not a desk agent of the {domain_id} desk")
        if command.get("confirmation_class") not in AUTHORITY_CLASSES:
            report.error("domains", f"{label}: invalid confirmation_class '{command.get('confirmation_class')}'")
    return names


def check_domains(
    registry: Any,
    human_teams: set[str],
    repos: dict[str, dict[str, Any]],
    report: Report,
    desk_root: Path = REPO_ROOT,
    org_agents: dict[str, Any] | None = None,
    org_commands: set[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Validate the `domains:` section against teams and repositories.

    Invariants: every repository sits in exactly one domain; a domain's
    owning_team is a declared team and matches the owning_team of each repo
    it lists; every listed repo exists under `repositories`; each repo's own
    `domain` field is a string that agrees with the domain that lists it.

    Optional `desk_agents:` / `desk_commands:` register the agents and commands that load
    only in a session opened at that domain's desk. Their names are unique across desks and
    never shadow an org agent or org command; a desk command's owner is one of that desk's
    agents.

    A domain entry without a usable `id` gets one clear error and is then
    skipped; the repos it lists are exempted from the "not listed" and
    "domain disagrees" checks so a single bad entry does not cascade.
    """
    org_agents = org_agents or {}
    org_commands = org_commands or set()
    seen_desk_agents: dict[str, str] = {}
    seen_desk_commands: set[str] = set()
    domains: dict[str, dict[str, Any]] = {}
    raw = registry.get("domains")
    if raw is None:
        return domains  # check_top_level already reported the missing key
    if not isinstance(raw, list) or not raw:
        report.error("domains", "'domains' must be a non-empty list")
        return domains

    listed_in: dict[str, list[str]] = {}  # repo name -> domain ids that list it
    in_unusable_entry: set[str] = set()  # repos listed by an entry whose id is missing/invalid
    for index, domain in enumerate(raw):
        if not isinstance(domain, dict):
            report.error("domains", f"entry {domain!r} must be a mapping")
            continue
        domain_id = domain.get("id")
        if not (isinstance(domain_id, str) and DOMAIN_ID_RE.match(domain_id)):
            title = domain.get("title")
            where = f"'{title}'" if isinstance(title, str) and title else f"#{index + 1}"
            report.error(
                "domains",
                f"entry {where}: id is missing or invalid (must be a string matching {DOMAIN_ID_RE.pattern}), got {domain_id!r}",
            )
            listed = domain.get("repos")
            if isinstance(listed, list):
                in_unusable_entry.update(name for name in listed if isinstance(name, str))
            continue
        label = domain_id
        require_keys(domain, ["title", "owning_team", "purpose", "repos", "desk"], "domains", label, report)
        if domain_id in domains:
            report.error("domains", f"duplicate domain id '{domain_id}'")
            continue
        domains[domain_id] = domain
        if not is_one_of(domain.get("owning_team"), human_teams):
            report.error("domains", f"{label}: owning_team '{domain.get('owning_team')}' is not a known human team")

        repo_list = domain.get("repos")
        if not isinstance(repo_list, list) or not repo_list:
            report.error("domains", f"{label}: repos must be a non-empty list")
            repo_list = []
        seen_here: set[str] = set()
        for repo_name in repo_list:
            if not isinstance(repo_name, str):
                report.error("domains", f"{label}: repos entry {repo_name!r} must be a string")
                continue
            if repo_name in seen_here:
                report.error("domains", f"{label}: repo '{repo_name}' is listed twice")
                continue
            seen_here.add(repo_name)
            if repo_name not in repos:
                report.error("domains", f"{label}: repo '{repo_name}' is not declared under repositories")
                continue
            listed_in.setdefault(repo_name, []).append(label)
            repo_team = repos[repo_name].get("owning_team")
            if repo_team != domain.get("owning_team"):
                report.error(
                    "domains",
                    f"{label}: repo '{repo_name}' owning_team '{repo_team}' differs from the domain owning_team '{domain.get('owning_team')}'",
                )

        expected_desk = DESK_PATH_FMT.format(id=domain_id)
        if domain.get("desk") != expected_desk:
            report.error("domains", f"{label}: desk must be '{expected_desk}', got {domain.get('desk')!r}")
        elif not (desk_root / expected_desk).is_dir():
            report.warn("domains", f"{label}: desk directory {expected_desk} does not exist yet (desk content ships separately)")

        desk_agents = check_desk_agents(domain_id, domain, org_agents, seen_desk_agents, report)
        check_desk_commands(domain_id, domain, desk_agents, org_commands, seen_desk_commands, report)

    for repo_name, repo in repos.items():
        if repo_name in in_unusable_entry:
            continue  # already explained by the single "id is missing or invalid" error
        owners = listed_in.get(repo_name, [])
        if not owners:
            report.error("domains", f"repo '{repo_name}' is not listed under any domain")
        elif len(owners) > 1:
            report.error("domains", f"repo '{repo_name}' is listed under more than one domain: {sorted(owners)}")
        if "domain" not in repo:
            continue  # check_repositories already reported the missing key
        declared = repo.get("domain")
        if not isinstance(declared, str) or not declared:
            report.error("domains", f"repo '{repo_name}': domain must be a non-empty string naming a declared domain, got {declared!r}")
        elif declared not in domains:
            report.error("domains", f"repo '{repo_name}': domain '{declared}' is not a declared domain")
        elif owners and declared != owners[0]:
            report.error("domains", f"repo '{repo_name}': domain field '{declared}' disagrees with the domain that lists it ('{owners[0]}')")
    return domains


def check_external_dependencies(
    registry: Any,
    human_teams: set[str],
    domains: dict[str, dict[str, Any]],
    report: Report,
) -> None:
    """Validate the optional `external_dependencies:` section (third-party repos the org consumes)."""
    raw = registry.get("external_dependencies")
    if raw is None:
        return
    if not isinstance(raw, list):
        report.error("external_dependencies", "'external_dependencies' must be a list")
        return
    ids: set[str] = set()
    for dep in raw:
        if not isinstance(dep, dict):
            report.error("external_dependencies", f"entry {dep!r} must be a mapping")
            continue
        dep_id = dep.get("id")
        label = str(dep_id or "<unnamed>")
        require_keys(
            dep,
            ["id", "repo", "visibility", "maintained_by", "purpose", "consumed_by", "owning_team", "state", "review_trigger"],
            "external_dependencies", label, report,
        )
        if dep_id is not None and not (isinstance(dep_id, str) and dep_id):
            report.error("external_dependencies", f"id {dep_id!r} must be a non-empty string")
        elif dep_id in ids:
            report.error("external_dependencies", f"duplicate id '{dep_id}'")
        elif dep_id:
            ids.add(dep_id)
        repo = dep.get("repo")
        if repo is not None and not (isinstance(repo, str) and EXTERNAL_REPO_RE.match(repo)):
            report.error("external_dependencies", f"{label}: repo {repo!r} must look like <account>/<name>")
        if not is_one_of(dep.get("visibility"), {"public", "private"}):
            report.error("external_dependencies", f"{label}: visibility must be 'public' or 'private', got {dep.get('visibility')!r}")
        if not is_one_of(dep.get("state"), VERIFICATION_STATES):
            report.error("external_dependencies", f"{label}: invalid state '{dep.get('state')}'")
        if not is_one_of(dep.get("owning_team"), human_teams):
            report.error("external_dependencies", f"{label}: owning_team '{dep.get('owning_team')}' is not a known human team")
        consumed_by = dep.get("consumed_by")
        if not isinstance(consumed_by, list) or not consumed_by:
            report.error("external_dependencies", f"{label}: consumed_by must be a non-empty list of domain ids")
        else:
            for consumer in consumed_by:
                if not is_one_of(consumer, domains):
                    report.error("external_dependencies", f"{label}: consumed_by '{consumer}' is not a declared domain")


# ---------------------------------------------------------------------------
# .claude discovery: registered-vs-on-disk drift
# ---------------------------------------------------------------------------

def discover_agents(directory: Path) -> dict[str, Path]:
    found: dict[str, Path] = {}
    if not directory.is_dir():
        return found
    for path in sorted(directory.glob("*.md")):
        found[path.stem] = path
    return found


def discover_commands(directory: Path) -> dict[str, Path]:
    found: dict[str, Path] = {}
    if not directory.is_dir():
        return found
    for path in sorted(directory.glob("*.md")):
        found[f"/{path.stem}"] = path
    return found


def check_agent_files(agent_names: set[str], directory: Path, area: str, report: Report, expect_repo_specific_marker: bool = False) -> None:
    on_disk = discover_agents(directory)
    missing = agent_names - on_disk.keys()
    unregistered = on_disk.keys() - agent_names
    for name in sorted(missing):
        report.error(area, f"registered agent '{name}' has no file in {directory.relative_to(REPO_ROOT)}")
    for name in sorted(unregistered):
        report.warn(area, f"file {on_disk[name].relative_to(REPO_ROOT)} is not registered under any known agent name")
    for path in on_disk.values():
        frontmatter = parse_frontmatter(path)
        if frontmatter is None:
            report.error(area, f"{path.relative_to(REPO_ROOT)}: missing or unparseable frontmatter")
            continue
        require_keys(frontmatter, ["name", "description", "tools", "model"], area, str(path.relative_to(REPO_ROOT)), report)
        if frontmatter.get("name") != path.stem:
            report.error(area, f"{path.relative_to(REPO_ROOT)}: frontmatter name '{frontmatter.get('name')}' does not match filename '{path.stem}'")
        if expect_repo_specific_marker and "<!-- repo-specific -->" not in path.read_text(encoding="utf-8"):
            report.warn(area, f"{path.relative_to(REPO_ROOT)}: shared-core file has no '<!-- repo-specific -->' marker for sync-shared-claude.sh")


def check_command_files(command_names: set[str], directory: Path, area: str, report: Report) -> None:
    on_disk = discover_commands(directory)
    missing = command_names - on_disk.keys()
    unregistered = on_disk.keys() - command_names
    for name in sorted(missing):
        report.error(area, f"registered command '{name}' has no file in {directory.relative_to(REPO_ROOT)}")
    for name in sorted(unregistered):
        report.warn(area, f"file {on_disk[name].relative_to(REPO_ROOT)} is not registered under any known command name")
    for path in on_disk.values():
        frontmatter = parse_frontmatter(path)
        if frontmatter is None or "description" not in frontmatter:
            report.error(area, f"{path.relative_to(REPO_ROOT)}: missing frontmatter 'description'")


def check_mutation_class_vs_tools(name: str, mutation_class: str, directory: Path, area: str, report: Report) -> None:
    path = directory / f"{name}.md"
    if not path.is_file():
        return
    frontmatter = parse_frontmatter(path)
    if not frontmatter:
        return
    tools = parse_tools(frontmatter)
    if mutation_class == "read-only" and tools & MUTATING_TOOLS:
        report.error(area, f"{name}: registered mutation_class is 'read-only' but frontmatter tools include {sorted(tools & MUTATING_TOOLS)}")


def check_organogram_coverage(org_agents: dict[str, Any], repo_core_team: dict[str, Any], report: Report) -> None:
    if not ORGANOGRAM_PATH.is_file():
        report.error("organogram", f"{ORGANOGRAM_PATH.relative_to(REPO_ROOT)} does not exist")
        return
    text = ORGANOGRAM_PATH.read_text(encoding="utf-8")
    for name in list(org_agents) + list(repo_core_team):
        if name not in text:
            report.warn("organogram", f"'{name}' is registered but not mentioned in organogram.md")


# ---------------------------------------------------------------------------
# Cross-repo checks (best-effort: sibling clones may not exist, e.g. in CI)
# ---------------------------------------------------------------------------

def load_settings_deny(path: Path) -> set[str] | None:
    if not path.is_file():
        return None
    try:
        data = load_json(path)
    except (json.JSONDecodeError, OSError):
        return None
    if not isinstance(data, dict):
        return None
    deny = ((data.get("permissions") or {}).get("deny")) or []
    return {str(d) for d in deny}


def find_workspace_root(start: Path) -> Path | None:
    """Nearest ancestor of `start` (inclusive) holding the workspace-root marker file."""
    for candidate in (start, *start.parents):
        if (candidate / ROOT_MARKER).is_file():
            return candidate
    return None


def default_workspace_root() -> Path:
    """Marker-located root (searched above this clone, so a marker inside the repo can never
    make the repo itself the root), else the parent of this clone -- the flat-layout default --
    or the parent of its domain folder when the clone sits in one (platform/.github)."""
    found = find_workspace_root(REPO_ROOT.parent)
    if found is not None:
        return found
    parent = REPO_ROOT.parent
    return parent.parent if parent.name in DOMAIN_DIRS else parent


def workspace_root_problem(workspace_root: Path) -> str | None:
    """Why this path cannot be the workspace root, or None. A domain folder (or _worktrees/) is
    never the root, and neither is a directory whose parent holds the marker: a stray marker
    inside platform/ (which holds .github plus its desk's CLAUDE.md) would otherwise make the
    platform desk the "root". Same rule as scripts/clean-workspace.sh and sync-workspace.sh."""
    resolved = workspace_root.resolve()
    if resolved.name.lower() in (*DOMAIN_DIRS, "_worktrees"):
        return f"{resolved} is a domain folder, not the workspace root (a stray {ROOT_MARKER} inside it? the marker belongs in the parent)"
    if (resolved.parent / ROOT_MARKER).is_file():
        return f"{resolved} sits inside the workspace root (its parent holds {ROOT_MARKER}); use that parent"
    return None


def resolve_repo(workspace_root: Path, name: str) -> Path | None:
    """Locate a repo clone under the workspace root: in a domain folder (<root>/<domain>/<name>,
    the target layout) or flat (<root>/<name>, the transition layout). Domain paths are tried
    first, the same order scripts/clean-workspace.sh uses when a repo exists at both. A real
    clone (has .git) wins over a bare directory, so a leftover empty folder at the old flat
    path never shadows the moved clone. None if neither exists."""
    found = [c for c in [*(workspace_root / d / name for d in DOMAIN_DIRS), workspace_root / name] if c.is_dir()]
    for candidate in found:
        if (candidate / ".git").exists():
            return candidate
    return found[0] if found else None


def check_settings_denylist(repos: dict[str, dict[str, Any]], workspace_root: Path, report: Report) -> None:
    """Compare each full-core/meta-core repo's actual .claude/settings.json deny list against
    the mandatory baseline in templates/_shared/.claude/settings.json.template. Repos may add
    domain-specific secret-path denies on top -- only a MISSING baseline entry is a finding
    (a missing push-deny in any full-core repo is caught automatically)."""
    baseline = load_settings_deny(REPO_ROOT / "templates" / "_shared" / ".claude" / "settings.json.template")
    if baseline is None:
        report.warn("settings-denylist", "could not load templates/_shared/.claude/settings.json.template -- skipped")
        return
    for name, repo in repos.items():
        if repo.get("team_policy") not in {"full-core", "meta-core"}:
            continue
        if name == ".github":
            settings_path = REPO_ROOT / ".claude" / "settings.json"
        else:
            sibling = resolve_repo(workspace_root, name)
            if sibling is None:
                report.warn("settings-denylist", f"{name}: sibling clone not found under {workspace_root} -- skipped local denylist check")
                continue
            settings_path = sibling / ".claude" / "settings.json"
        actual = load_settings_deny(settings_path)
        if actual is None:
            report.error("settings-denylist", f"{name}: {settings_path} missing or unparseable")
            continue
        missing = baseline - actual
        if missing:
            report.error("settings-denylist", f"{name}: .claude/settings.json is missing mandatory baseline deny(s) {sorted(missing)}")


def check_workspace_denylists(domain_ids: Iterable[str], report: Report, workspace_dir: Path | None = None) -> None:
    """The canonical settings of the workspace root and of every domain desk hold the same
    mandatory deny baseline as a repo, and every Bash(...) deny has its PowerShell(...) twin:
    a rule for one shell does not stop the other."""
    baseline = load_settings_deny(REPO_ROOT / "templates" / "_shared" / ".claude" / "settings.json.template")
    if baseline is None:
        report.warn("workspace-denylist", "could not load templates/_shared/.claude/settings.json.template -- not checked")
        return
    base = workspace_dir if workspace_dir is not None else REPO_ROOT / "workspace"
    for folder in (base, *(base / "domains" / d for d in domain_ids)):
        path = folder / ".claude" / "settings.json"
        rel = path.relative_to(base).as_posix()
        actual = load_settings_deny(path)
        if actual is None:
            report.error("workspace-denylist", f"{rel} missing or unparseable")
            continue
        missing = baseline - actual
        if missing:
            report.error("workspace-denylist", f"{rel} is missing mandatory baseline deny(s) {sorted(missing)}")
        twins = {"PowerShell(" + d[len("Bash("):] for d in actual if d.startswith("Bash(")} - actual
        if twins:
            report.error("workspace-denylist", f"{rel} denies the Bash form only, missing {sorted(twins)}")


def check_sibling_repo_teams(repos: dict[str, dict[str, Any]], repo_core_team: dict[str, Any], workspace_root: Path, report: Report) -> None:
    for name, repo in repos.items():
        if repo.get("team_policy") not in {"full-core", "meta-core"}:
            continue
        if name == ".github":
            agents_dir = REPO_ROOT / ".claude" / "agents"
        else:
            sibling = resolve_repo(workspace_root, name)
            if sibling is None:
                report.warn("repositories", f"{name}: sibling clone not found under {workspace_root} -- skipped local team check")
                continue
            agents_dir = sibling / ".claude" / "agents"
        on_disk = discover_agents(agents_dir)
        missing = repo_core_team.keys() - on_disk.keys()
        if missing:
            report.error("repositories", f"{name}: missing core role file(s) {sorted(missing)} under {agents_dir}")


def check_sibling_repo_domain_agents(repos: dict[str, dict[str, Any]], repo_core_team: dict[str, Any], workspace_root: Path, report: Report) -> None:
    """Compare each full-core/meta-core repo's registered domain_agents + extra_qa_gates
    against the domain-specific agent files actually on disk (agent files beyond the 4 shared
    core roles). This is what would have caught MediaRefinery/Uploadarr shipping real domain
    engineers with an empty registered domain_agents: [], and HomeAssistant's yaml-engineer
    file going unregistered.

    extra_orchestration is deliberately excluded from this comparison: it can name a process
    or command rather than an agent file -- e.g. HomeAssistant's dry-run-deploy refers to the
    /deploy-dry-run command (which dispatches release-operator), not a .claude/agents/*.md
    file -- so it is not comparable to disk the same way domain_agents/extra_qa_gates are."""
    for name, repo in repos.items():
        if repo.get("team_policy") not in {"full-core", "meta-core"}:
            continue
        if name == ".github":
            agents_dir = REPO_ROOT / ".claude" / "agents"
        else:
            sibling = resolve_repo(workspace_root, name)
            if sibling is None:
                report.warn("repositories", f"{name}: sibling clone not found under {workspace_root} -- skipped domain-agent check")
                continue
            agents_dir = sibling / ".claude" / "agents"
        on_disk = discover_agents(agents_dir)
        domain_on_disk = on_disk.keys() - repo_core_team.keys()
        registered = set(repo.get("domain_agents") or []) | set(repo.get("extra_qa_gates") or [])
        missing = registered - domain_on_disk
        unregistered = domain_on_disk - registered
        for n in sorted(missing):
            report.error("repositories", f"{name}: registered domain agent '{n}' has no file under {agents_dir}")
        for n in sorted(unregistered):
            report.warn("repositories", f"{name}: file {agents_dir / (n + '.md')} is not registered in domain_agents/extra_qa_gates")


def check_command_content_invariants(report: Report) -> None:
    """Machine-verify orchestration properties that are only ever asserted in hand-authored
    prose: the shared /execute command must actually contain the mandatory security-auditor
    trigger and the rerun-after-fix rule, and /dispatch must actually name both the handoff
    and handback packets and state that repo-tier agents are not directly available at the
    org root. This catches a future edit that silently drops one of these properties from the
    command file even though the registry still claims the behavior exists."""
    checks = [
        (
            REPO_ROOT / "templates" / "_shared" / ".claude" / "commands" / "execute.md",
            [
                "security-auditor",
                "rerun the QA gate",
                "Stop and report on the first failed gate",
            ],
        ),
        (
            REPO_ROOT / "templates" / "_shared" / "CLAUDE.md.template",
            [
                "never a local fork",
            ],
        ),
        (
            REPO_ROOT / "workspace" / ".claude" / "commands" / "dispatch.md",
            [
                "Handoff packet (org → repo)",
                "Handback packet (repo → org)",
                "repo-tier agents only load there",
            ],
        ),
    ]
    for path, phrases in checks:
        if not path.is_file():
            report.error("command-content", f"{path.relative_to(REPO_ROOT)} does not exist")
            continue
        text = path.read_text(encoding="utf-8")
        for phrase in phrases:
            if phrase not in text:
                report.error("command-content", f"{path.relative_to(REPO_ROOT)}: missing required phrase {phrase!r}")


def workspace_sync_plan(src: Path, workspace_root: Path) -> tuple[list[tuple[Path, Path]], list[str], list[str], list[str]]:
    """The managed set scripts/sync-workspace.sh uses, computed the same way (keep the two in
    step). Returns (pairs, active_domains, skipped_domains, stale):

    - pairs: (canonical file, destination file) -- everything under workspace/ except
      README.md and .backups/, with workspace/domains/<d>/X mapped to <root>/<d>/X;
    - active_domains / skipped_domains: a domain desk renders only into a folder that already
      exists at the root (and is not itself a repo clone); the rest are skipped, not drift;
    - stale: destination files (root-relative) under a managed .claude/ subtree (agents/,
      commands/, and any directory canonical .claude/ ships) that canonical no longer has.
    """
    pairs: list[tuple[Path, Path]] = []
    for path in sorted(src.rglob("*")):
        rel = path.relative_to(src)
        if not path.is_file() or path.name == "README.md" or ".backups" in rel.parts or rel.parts[0] == "domains":
            continue
        pairs.append((path, workspace_root / rel))
    active: list[str] = []
    skipped: list[str] = []
    domains_dir = src / "domains"
    if domains_dir.is_dir():
        for dd in sorted(p for p in domains_dir.iterdir() if p.is_dir()):
            if not DOMAIN_NAME_RE.fullmatch(dd.name):
                continue
            target = workspace_root / dd.name
            if target.is_dir() and not (target / ".git").exists():
                active.append(dd.name)
            else:
                skipped.append(dd.name)
        for d in active:
            for path in sorted((domains_dir / d).rglob("*")):
                if path.is_file() and path.name != "README.md":
                    pairs.append((path, workspace_root / d / path.relative_to(domains_dir / d)))
    managed_dests = {dest for _, dest in pairs}
    stale: list[str] = []
    for base in ["", *active]:
        canon_claude = (src / "domains" / base / ".claude") if base else (src / ".claude")
        dest_claude = (workspace_root / base / ".claude") if base else (workspace_root / ".claude")
        subs = ["agents", "commands"]
        if canon_claude.is_dir():
            subs += [s.name for s in sorted(canon_claude.iterdir()) if s.is_dir() and s.name not in subs]
        for sub in subs:
            sub_dir = dest_claude / sub
            if not sub_dir.is_dir():
                continue
            for path in sorted(sub_dir.rglob("*")):
                if path.is_file() and path.name != "README.md" and path not in managed_dests:
                    stale.append(path.relative_to(workspace_root).as_posix())
    return pairs, active, skipped, stale


def check_workspace_sync_drift(workspace_root: Path, report: Report) -> None:
    """Compare the canonical workspace/ layer here against its generated copy at the org
    workspace root -- the same comparison scripts/sync-workspace.sh --check performs (reused
    logic and the same "managed files" definition, not a second sync mechanism; this only
    reads, it never writes -- the actual copy remains that script's job, run separately with
    human confirmation). Only meaningful from a full org workspace checkout; an isolated
    .github-only clone (most CI runs) has no root copy to compare against, which is WARN, not
    a failure of this check. Drift itself is also WARN, not ERROR: refreshing the root copy is
    a separate, human-confirmed sync-workspace.sh run, so this reports pending-rollout state
    like the other not-yet-synced findings in this script."""
    src = REPO_ROOT / "workspace"
    sentinel_repos = ["MediaRefinery", "Uploadarr"]
    if not all(resolve_repo(workspace_root, r) is not None for r in sentinel_repos):
        report.warn("workspace-sync", "no full org workspace checkout found (sibling repo clones absent) -- skipped, expected in an isolated .github-only clone")
        return
    pairs, _active, _skipped, stale = workspace_sync_plan(src, workspace_root)
    drifted: list[str] = []
    missing: list[str] = []
    for path, dest in pairs:
        rel = dest.relative_to(workspace_root).as_posix()
        if not dest.is_file():
            missing.append(rel)
        elif path.read_bytes() != dest.read_bytes():
            drifted.append(rel)
    if drifted or missing or stale:
        detail = []
        if drifted:
            detail.append(f"drifted: {sorted(drifted)}")
        if missing:
            detail.append(f"missing at root: {sorted(missing)}")
        if stale:
            detail.append(f"stale at root (removed from canonical): {sorted(stale)}")
        report.warn("workspace-sync", f"generated workspace root is out of sync with canonical workspace/ ({'; '.join(detail)}) -- run scripts/sync-workspace.sh to refresh (human-confirmed)")


# ---------------------------------------------------------------------------
# Optional live GitHub checks
# ---------------------------------------------------------------------------

def gh_default_branch(repo: str) -> str | None:
    try:
        result = subprocess.run(
            ["gh", "api", f"repos/AutomationNexus/{repo}", "--jq", ".default_branch"],
            check=True, text=True, capture_output=True, timeout=30,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError):
        return None
    return result.stdout.strip() or None


def gh_api(path: str) -> tuple[Any | None, int | None, str | None]:
    """Best-effort GET against the GitHub API via gh. Returns (data, http_status, error_text).

    data is None on any failure. http_status is parsed from gh's error text when available
    (e.g. 404 = does not exist yet, 403 = permission-limited) so callers can tell "not rolled
    out yet" apart from "couldn't check" without guessing from message text.
    """
    try:
        result = subprocess.run(
            ["gh", "api", path], check=True, text=True, capture_output=True, timeout=30,
        )
    except FileNotFoundError:
        return None, None, "gh CLI not found"
    except subprocess.TimeoutExpired:
        return None, None, "timed out"
    except subprocess.CalledProcessError as exc:
        stderr = (exc.stderr or "").strip()
        match = re.search(r"HTTP (\d\d\d)", stderr)
        status = int(match.group(1)) if match else None
        return None, status, stderr or f"gh api {path} failed"
    text = result.stdout.strip()
    if not text:
        return None, 200, None
    try:
        return json.loads(text), 200, None
    except json.JSONDecodeError:
        return text, 200, None


def check_live(repos: dict[str, dict[str, Any]], report: Report) -> None:
    for name, repo in repos.items():
        live_branch = gh_default_branch(name)
        if live_branch is None:
            report.warn("live", f"{name}: default branch not checked (permission-limited or gh unavailable)")
            continue
        expected = repo.get("default_branch")
        if live_branch != expected:
            report.error("live", f"{name}: registry says default_branch='{expected}', GitHub reports '{live_branch}'")


def check_live_unregistered_repos(repos: dict[str, dict[str, Any]], report: Report) -> None:
    """Every repo the org has on GitHub is registered. A token that sees only part of the org
    finds only part of the gaps; archived repos are out of scope."""
    live: set[str] = set()
    page = 1
    while True:
        data, status, err = gh_api(f"orgs/AutomationNexus/repos?per_page=100&page={page}")
        if not isinstance(data, list):
            report.warn("live-repositories", f"unregistered repos not checked: could not list the org's repos ({err or status or 'unknown error'})")
            break
        live |= {r["name"] for r in data if not r.get("archived")}
        if len(data) < 100:
            break
        page += 1
    for name in sorted(live - repos.keys()):
        report.warn("live-repositories", f"{name}: exists on GitHub but is not in registry.yml")


def check_live_security_and_rulesets(repos: dict[str, dict[str, Any]], report: Report) -> None:
    """Security features and branch protection of the public repos, WARN only. GitHub Free has
    no rulesets or branch protection on private repos (see rulesets/README.md) -- those rely on
    CI guards + auto-revert instead, so absence there is not a finding at all. A public repo
    may use a ruleset or classic branch protection; either one counts."""
    for name, repo in repos.items():
        data, status, err = gh_api(f"repos/AutomationNexus/{name}")
        if data is None or not isinstance(data, dict):
            report.warn("live-security", f"{name}: not checked, could not query repo metadata ({err or status or 'unknown error'})")
            continue
        if data.get("visibility") != "public":
            continue
        sec = data.get("security_and_analysis")
        if not sec:
            report.warn("live-security", f"{name}: security settings not checked, this token cannot see them (permission-limited)")
        else:
            wanted = ("secret_scanning", "secret_scanning_push_protection", "dependabot_security_updates")
            disabled = [k for k in wanted if ((sec.get(k) or {}).get("status")) != "enabled"]
            if disabled:
                report.warn("live-security", f"{name}: public repo, security feature(s) not enabled: {sorted(disabled)}")

        rulesets, rstatus, rerr = gh_api(f"repos/AutomationNexus/{name}/rulesets")
        if rulesets is None:
            report.warn("live-rulesets", f"{name}: rulesets not checked ({rerr or rstatus or 'unknown error'})")
        elif not rulesets:
            default = str(repo.get("default_branch", "main"))
            for branch in [default, "main"] if default == "dev" else [default]:
                info, bstatus, berr = gh_api(f"repos/AutomationNexus/{name}/branches/{branch}")
                if not isinstance(info, dict):
                    report.warn("live-rulesets", f"{name}: protection of '{branch}' not checked ({berr or bstatus or 'unknown error'})")
                elif not info.get("protected"):
                    report.warn("live-rulesets", f"{name}: public repo, '{branch}' has neither a ruleset nor branch protection")


def check_live_teams(team_states: dict[str, Any], report: Report) -> None:
    """The registry state of each human team against GitHub: 'active' means it exists."""
    for slug, state in sorted(team_states.items()):
        data, status, err = gh_api(f"orgs/AutomationNexus/teams/{slug}")
        if data is not None:
            if state == "desired":
                report.warn("live-teams", f"{slug}: exists live -- once membership/permissions are verified, update its registry.yml state from 'desired' to 'active'")
        elif status == 404:
            if state == "active":
                report.warn("live-teams", f"{slug}: registry state is 'active', but the team does not exist on GitHub or is hidden from this token")
        else:
            report.warn("live-teams", f"{slug}: not checked, could not query ({err or 'unknown error'})")


def check_live_codeowners(repos: dict[str, dict[str, Any]], human_team_slugs: set[str], report: Report) -> None:
    import base64

    for name, repo in repos.items():
        branch = repo.get("default_branch", "main")
        data, status, err = gh_api(f"repos/AutomationNexus/{name}/contents/.github/CODEOWNERS?ref={branch}")
        if data is None:
            if status == 404:
                report.warn("live-codeowners", f"{name}: no CODEOWNERS file on '{branch}'")
            else:
                report.warn("live-codeowners", f"{name}: CODEOWNERS not checked ({err or 'unknown error'})")
            continue
        if not isinstance(data, dict) or "content" not in data:
            report.warn("live-codeowners", f"{name}: CODEOWNERS content response was not in the expected shape -- not checked")
            continue
        try:
            text = base64.b64decode(data["content"]).decode("utf-8", errors="replace")
        except (ValueError, TypeError):
            report.warn("live-codeowners", f"{name}: CODEOWNERS present but could not decode content -- not checked")
            continue
        referenced = set(re.findall(r"@AutomationNexus/([\w-]+)", text))
        unknown = referenced - human_team_slugs
        if unknown:
            report.error("live-codeowners", f"{name}: CODEOWNERS references unknown team slug(s) {sorted(unknown)}")

        found, estatus, eerr = gh_api(f"repos/AutomationNexus/{name}/codeowners/errors?ref={branch}")
        if not isinstance(found, dict):
            report.warn("live-codeowners", f"{name}: CODEOWNERS errors not checked ({eerr or estatus or 'unknown error'})")
        elif found.get("errors"):
            lines = "; ".join(f"line {e.get('line')}: {e.get('kind')}" for e in found["errors"])
            report.warn("live-codeowners", f"{name}: GitHub reports CODEOWNERS errors ({lines})")

        # GitHub accepts a team as code owner only when it has write access to the repo itself.
        granted, tstatus, terr = gh_api(f"repos/AutomationNexus/{name}/teams?per_page=100")
        if not isinstance(granted, list):
            report.warn("live-codeowners", f"{name}: owner teams not checked ({terr or tstatus or 'unknown error'})")
            continue
        access = {t.get("slug"): t.get("permission") for t in granted}
        weak = [f"{slug} ({access.get(slug, 'no access')})" for slug in sorted(referenced & human_team_slugs) if access.get(slug) in {None, "pull", "triage"}]
        if weak:
            report.warn("live-codeowners", f"{name}: team(s) without write access cannot be code owners: {', '.join(weak)}")


def check_live_labels(repos: dict[str, dict[str, Any]], report: Report) -> None:
    """No canonical label taxonomy is registered in registry.yml yet -- this only confirms the labels API is reachable per repo so a future
    taxonomy check has something to validate against. Reachability failures are permission-
    limited; there is nothing to assert about label content until a taxonomy is registered."""
    for name in repos:
        data, status, err = gh_api(f"repos/AutomationNexus/{name}/labels")
        if data is None:
            report.warn("live-labels", f"{name}: labels not checked ({err or status or 'unknown error'})")


def check_live_projects(report: Report) -> None:
    query = 'query=query { organization(login: "AutomationNexus") { projectsV2(first: 20) { nodes { title } } } }'
    try:
        result = subprocess.run(
            ["gh", "api", "graphql", "-f", query], check=False, text=True, capture_output=True, timeout=30,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError) as exc:
        report.warn("live-projects", f"org Projects v2 not checked ({exc})")
        return
    raw = result.stdout.strip() or result.stderr.strip()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        report.warn("live-projects", "org Projects v2 not checked (unparseable response)")
        return
    if isinstance(data, dict) and data.get("errors"):
        messages = "; ".join(str(e.get("message", e)) for e in data["errors"])
        report.warn("live-projects", f"org Projects v2 not checked: {messages} (permission-limited)")
        return
    nodes = (((data.get("data") or {}).get("organization") or {}).get("projectsV2") or {}).get("nodes", [])
    if not nodes:
        report.warn("live-projects", "no org Projects v2 board found")


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="also query live GitHub state via gh (best-effort)")
    parser.add_argument("--workspace-root", type=Path, default=default_workspace_root(), help="workspace root holding the repo clones, flat or under domain folders (default: the ancestor holding .an-workspace-root, else the parent of this repo)")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    report = Report()

    root_problem = workspace_root_problem(args.workspace_root)
    if root_problem is not None:
        print(f"ERROR: --workspace-root: {root_problem}", file=sys.stderr)
        return 2

    if not REGISTRY_PATH.is_file():
        print(f"ERROR: {REGISTRY_PATH} not found", file=sys.stderr)
        return 2
    registry = load_yaml(REGISTRY_PATH)

    check_top_level(registry, report)
    validate_schema(registry, report)

    human_teams = check_human_teams(registry, report)
    org_agents = check_org_agents(registry, report)
    org_command_names = check_org_commands(registry, org_agents, report)
    repo_core_team = check_repo_core_team(registry, report)
    repo_core_command_names = check_repo_core_commands(registry, repo_core_team, report)
    check_authority_classes(registry, report)
    repos = check_repositories(registry, human_teams, report)
    check_exceptions(registry, human_teams, report)
    domains = check_domains(registry, human_teams, repos, report, org_agents=org_agents, org_commands=org_command_names)
    check_external_dependencies(registry, human_teams, domains, report)

    check_agent_files(set(org_agents), REPO_ROOT / "workspace" / ".claude" / "agents", "workspace-agents", report)
    check_command_files(org_command_names, REPO_ROOT / "workspace" / ".claude" / "commands", "workspace-commands", report)
    check_agent_files(set(repo_core_team), REPO_ROOT / "templates" / "_shared" / ".claude" / "agents", "shared-core-agents", report, expect_repo_specific_marker=True)
    check_command_files(repo_core_command_names, REPO_ROOT / "templates" / "_shared" / ".claude" / "commands", "shared-core-commands", report)
    check_agent_files(set(repo_core_team) | {"workflow-engineer"}, REPO_ROOT / ".claude" / "agents", "meta-repo-agents", report)

    # Domain desks: agents/commands registered under `domains[].desk_agents` / `desk_commands`
    # must exist on disk in that desk's .claude/ subtree, and nothing on disk may go unregistered.
    for domain_id, domain in domains.items():
        desk_claude = REPO_ROOT / "workspace" / "domains" / domain_id / ".claude"
        desk_agents = {
            agent["name"]: agent
            for agent in (domain.get("desk_agents") or [])
            if isinstance(agent, dict) and isinstance(agent.get("name"), str)
        } if isinstance(domain.get("desk_agents"), list) else {}
        desk_commands = {
            command["name"]: command
            for command in (domain.get("desk_commands") or [])
            if isinstance(command, dict) and isinstance(command.get("name"), str)
        } if isinstance(domain.get("desk_commands"), list) else {}
        if desk_agents or (desk_claude / "agents").is_dir():
            check_agent_files(set(desk_agents), desk_claude / "agents", f"desk-{domain_id}-agents", report)
            for agent_name, agent in desk_agents.items():
                check_mutation_class_vs_tools(agent_name, str(agent.get("mutation_class", "")), desk_claude / "agents", f"desk-{domain_id}-agents", report)
        if desk_commands or (desk_claude / "commands").is_dir():
            check_command_files(set(desk_commands), desk_claude / "commands", f"desk-{domain_id}-commands", report)

    for agent_name, agent in org_agents.items():
        check_mutation_class_vs_tools(agent_name, agent.get("mutation_class", ""), REPO_ROOT / "workspace" / ".claude" / "agents", "workspace-agents", report)
    for role_name, role in repo_core_team.items():
        check_mutation_class_vs_tools(role_name, role.get("mutation_class", ""), REPO_ROOT / "templates" / "_shared" / ".claude" / "agents", "shared-core-agents", report)
        check_mutation_class_vs_tools(role_name, role.get("mutation_class", ""), REPO_ROOT / ".claude" / "agents", "meta-repo-agents", report)

    check_organogram_coverage(org_agents, repo_core_team, report)
    check_sibling_repo_teams(repos, repo_core_team, args.workspace_root, report)
    check_sibling_repo_domain_agents(repos, repo_core_team, args.workspace_root, report)
    check_settings_denylist(repos, args.workspace_root, report)
    check_workspace_denylists(domains, report)
    check_command_content_invariants(report)
    check_workspace_sync_drift(args.workspace_root, report)

    if args.live:
        check_live(repos, report)
        check_live_unregistered_repos(repos, report)
        check_live_security_and_rulesets(repos, report)
        check_live_teams({t["slug"]: t.get("state") for t in registry["human_teams"] if t.get("slug") in human_teams}, report)
        check_live_codeowners(repos, human_teams, report)
        check_live_labels(repos, report)
        check_live_projects(report)

    print(report.render())
    return 1 if report.has_errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
