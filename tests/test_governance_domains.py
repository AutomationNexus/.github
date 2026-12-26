"""Domain-model checks for governance/registry.yml and scripts/validate-governance.py.

Two groups: assertions about the real, committed registry (the three domains, every
repo in exactly one, retired teams/repos gone, no addresses in a public file) and
synthetic registries that prove each validator failure mode actually fires. Read-only:
no GitHub call, no branch touched.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import re
import tempfile
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
VALIDATOR_PATH = REPO_ROOT / "scripts" / "validate-governance.py"
REGISTRY_TEXT_PATH = REPO_ROOT / "governance" / "registry.yml"

EXPECTED_DOMAINS = {"platform", "cognitivesystems", "apps"}


def _load_validator_module() -> Any:
    # The script name has a hyphen, so load it by path (same approach as the
    # scenario tests) instead of re-implementing its parsing.
    spec = importlib.util.spec_from_file_location("validate_governance", VALIDATOR_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


VALIDATOR = _load_validator_module()


def messages(report: Any, level: str) -> list[str]:
    return [f"{area}: {msg}" for lvl, area, msg in report.findings if lvl == level]


def any_contains(items: list[str], needle: str) -> bool:
    return any(needle in item for item in items)


def rule_matches(rule: str, shell: str, command: str) -> bool:
    """Claude Code's matching: a star is any text, `:*` at the end means "starts with this"."""
    if not (rule.startswith(f"{shell}(") and rule.endswith(")")):
        return False
    pattern = rule[len(shell) + 1 : -1]
    if pattern.endswith(":*"):
        pattern = pattern[:-2] + "*"
    regex = ".*".join(re.escape(part) for part in pattern.split("*"))
    return re.fullmatch(regex, command, re.DOTALL) is not None


class RealRegistryDomainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.registry: dict[str, Any] = VALIDATOR.load_yaml(VALIDATOR.REGISTRY_PATH)
        cls.repos = {r["repo"]: r for r in cls.registry["repositories"]}
        cls.domains = {d["id"]: d for d in cls.registry["domains"]}
        cls.team_slugs = {t["slug"] for t in cls.registry["human_teams"]}

    def test_three_domains(self) -> None:
        self.assertEqual(set(self.domains), EXPECTED_DOMAINS)

    def test_every_repo_in_exactly_one_domain(self) -> None:
        counts: dict[str, int] = {}
        for domain in self.domains.values():
            for name in domain["repos"]:
                counts[name] = counts.get(name, 0) + 1
        self.assertEqual(set(counts), set(self.repos))
        self.assertEqual({n for n, c in counts.items() if c != 1}, set())

    def test_repo_domain_field_matches_listing(self) -> None:
        for domain_id, domain in self.domains.items():
            for name in domain["repos"]:
                self.assertEqual(self.repos[name]["domain"], domain_id, name)
                self.assertEqual(self.repos[name]["owning_team"], domain["owning_team"], name)

    def test_domain_teams_are_declared(self) -> None:
        for domain in self.domains.values():
            self.assertIn(domain["owning_team"], self.team_slugs)

    def test_domain_membership(self) -> None:
        self.assertEqual(
            set(self.domains["platform"]["repos"]),
            {".github"},
        )
        self.assertEqual(set(self.domains["cognitivesystems"]["repos"]), {"Proxmox_Systems", "MikroTik_Systems", "HomeAssistant", "Topology"})
        self.assertEqual(set(self.domains["apps"]["repos"]), {"StackHull", "Uploadarr", "Memberarr", "MediaRefinery"})

    def test_validator_domain_checks_report_no_errors(self) -> None:
        report = VALIDATOR.Report()
        human_teams = VALIDATOR.check_human_teams(self.registry, report)
        repos = VALIDATOR.check_repositories(self.registry, human_teams, report)
        domains = VALIDATOR.check_domains(self.registry, human_teams, repos, report)
        VALIDATOR.check_external_dependencies(self.registry, human_teams, domains, report)
        self.assertEqual(messages(report, "ERROR"), [])

    @unittest.skipIf(VALIDATOR.jsonschema is None, "jsonschema not installed")
    def test_registry_conforms_to_schema(self) -> None:
        report = VALIDATOR.Report()
        VALIDATOR.validate_schema(self.registry, report)
        self.assertEqual(messages(report, "ERROR"), [])

    def test_stackhull_replaces_cognitivesystems_as_repo_name(self) -> None:
        self.assertIn("StackHull", self.repos)
        self.assertNotIn("CognitiveSystems", self.repos)
        stackhull = self.repos["StackHull"]
        self.assertEqual(stackhull["default_branch"], "dev")   # dev/main flow since 2026-12-21
        self.assertTrue(stackhull["dev_only_files"])
        self.assertEqual(stackhull["domain"], "apps")
        self.assertEqual(stackhull["owning_team"], "automationnexus-apps")

    def test_retired_teams_and_repos_are_gone(self) -> None:
        self.assertNotIn("automationnexus-app-maintainers", self.team_slugs)
        for retired in ("LSIOCatalog", "ProfilarrDatabase"):
            self.assertNotIn(retired, self.repos)
        exception_ids = {e["id"] for e in self.registry["exceptions"]}
        self.assertNotIn("profilarr-mirror-sync-push", exception_ids)

    def test_domain_teams_exist(self) -> None:
        for slug in ("automationnexus-cognitivesystems", "automationnexus-apps"):
            self.assertIn(slug, self.team_slugs)
        self.assertNotIn("automationnexus-stackhull", self.team_slugs)   # merged into apps 2026-12-20

    def test_stackhull_exceptions_recorded(self) -> None:
        by_id = {e["id"]: e for e in self.registry["exceptions"]}
        self.assertNotIn("stackhull-main-only", by_id)   # retired 2026-12-21 (dev/main flow)
        self.assertIn("StackHull", by_id["public-repo-ci-github-hosted"]["description"])

    def test_external_dependency_arcrunner_recorded(self) -> None:
        deps = {d["id"]: d for d in self.registry["external_dependencies"]}
        dep = deps["arcrunner-image"]
        self.assertEqual(dep["repo"], "ghostkernel-core/ARCRunner")
        self.assertEqual(dep["visibility"], "public")
        self.assertTrue(set(dep["consumed_by"]) <= EXPECTED_DOMAINS)

    def test_registry_text_has_no_ip_addresses(self) -> None:
        # This repository is public: the registry must not carry addresses.
        text = REGISTRY_TEXT_PATH.read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", text))

    def test_validator_domain_dirs_match_registry_when_defined(self) -> None:
        # The workspace-tooling validator constants (when present) must track the registry.
        dirs = getattr(VALIDATOR, "DOMAIN_DIRS", None)
        if dirs is None:
            self.skipTest("validator does not define DOMAIN_DIRS yet")
        self.assertEqual(set(dirs), set(self.domains))

    def test_every_domain_has_a_desk_claude_md(self) -> None:
        # Each registered domain ships its desk rules; sync-workspace.sh renders them
        # to <root>/<domain>/CLAUDE.md once that folder exists.
        for domain_id, domain in self.domains.items():
            desk = REPO_ROOT / domain["desk"]
            self.assertEqual(desk, REPO_ROOT / "workspace" / "domains" / domain_id)
            claude_md = desk / "CLAUDE.md"
            self.assertTrue(claude_md.is_file(), f"{domain_id}: missing {claude_md.relative_to(REPO_ROOT)}")
            text = claude_md.read_text(encoding="utf-8")
            self.assertIn(f"# CLAUDE.md \u2014 {domain_id} desk", text, domain_id)
            for repo_name in domain["repos"]:
                self.assertIn(repo_name, text, f"{domain_id}: desk CLAUDE.md does not mention repo {repo_name}")

    def test_every_domain_desk_settings_deny_secret_reads_and_apply_paths(self) -> None:
        required_read = ["Read(**/*.pem)", "Read(**/*.key)", "Read(**/*.agekey)", "Read(**/.env)", "Read(**/state.json)"]
        required_bash = ["git reset --hard", "git clean"]
        for domain_id in self.domains:
            path = REPO_ROOT / "workspace" / "domains" / domain_id / ".claude" / "settings.json"
            self.assertTrue(path.is_file(), f"{domain_id}: missing {path.relative_to(REPO_ROOT)}")
            permissions = json.loads(path.read_text(encoding="utf-8"))["permissions"]
            deny = permissions["deny"]
            for entry in required_read:
                self.assertIn(entry, deny, f"{domain_id}: deny list lacks {entry}")
            for needle in required_bash:
                self.assertTrue(any(needle in item and item.startswith("Bash(") for item in deny), f"{domain_id}: deny list lacks Bash {needle}")
            for tool in ("guarded-apply", "deploy-to-haos", "push-dashboard"):
                self.assertTrue(any(tool in item and item.startswith("Bash(") for item in deny), f"{domain_id}: deny list lacks Bash {tool}")
            for trunk in ("dev", "main", "master"):
                self.assertTrue(any(item.startswith("Bash(git push origin") and trunk in item for item in deny), f"{domain_id}: deny list lacks push to {trunk}")
            # Owner's decision 2026-12-23: raw ssh/scp run without a prompt (an `ask` rule
            # prompts even in bypass mode). Bash rules do not cover the PowerShell tool.
            self.assertFalse(set(permissions.get("ask", [])) & {"Bash(ssh:*)", "Bash(scp:*)"}, domain_id)
            missing = {"PowerShell" + item[4:] for item in deny if item.startswith("Bash(")} - set(deny)
            self.assertFalse(missing, f"{domain_id}: Bash deny without a PowerShell twin: {sorted(missing)}")

    def test_live_writes_are_refused_at_the_root_and_at_every_desk(self) -> None:
        # Writes to a host, a router or Home Assistant ask in the repo that owns the tool.
        # `.claude/` does not cascade, so a session above that repo has to refuse them.
        writes = [
            r"tools\guarded-apply.cmd host-a some-change -ConfirmWrite",
            "/c/work/cognitivesystems/Proxmox_Systems/tools/guarded-apply.cmd host-a some-change -confirmwrite",
            r'"C:\work\cognitivesystems\MikroTik_Systems\tools\guarded-apply.cmd" hub some-change -Co',
            r"HomeAssistant\tools\ha-request.cmd -Method POST -Path api/services/light/turn_on -ConfirmWrite",
            r"tools\mirror-retention.cmd -ConfirmPrune",
            r"tools\mirror-normalize.cmd -ConfirmMove",
            "/c/work/cognitivesystems/HomeAssistant/tools/deploy-to-haos.cmd -ExpectedBranch dev",
            r"C:\work\cognitivesystems\HomeAssistant\tools\deploy-to-haos.cmd -ExpectedBranch dev",
            r"cognitivesystems\HomeAssistant\tools\push-dashboard.cmd",
            r"tools\push-dashboard.cmd",
            "./deploy-to-haos.cmd -ExpectedBranch dev",
            r".\deploy-to-haos.cmd -ExpectedBranch dev",
            "../HomeAssistant/tools/push-dashboard.cmd",
            "~/work/cognitivesystems/HomeAssistant/tools/deploy-to-haos.cmd",
            "$HOME/work/cognitivesystems/HomeAssistant/tools/push-dashboard.cmd",
            "'C:/work/cognitivesystems/HomeAssistant/tools/deploy-to-haos.cmd' -ExpectedBranch dev",
            "_worktrees/HomeAssistant-example/tools/deploy-to-haos.cmd",
        ]
        # At the root, reading about these tools stays free; a desk refuses some of it as before.
        # Claude Code compares a pipe as a whole too, so a read that ends in "| head -c 500" is
        # refused: its -c looks like the short form of -ConfirmWrite. "head -n" is the way.
        reads_at_the_root = [
            r"cognitivesystems\Proxmox_Systems\tools\guarded-apply.cmd host-a some-change",
            r"cognitivesystems\HomeAssistant\tools\ha-request.cmd -Method GET -Path api/states",
            "cognitivesystems/HomeAssistant/tools/ha-request.cmd -Method GET -Path api/states | head -n 5",
            r"tools\mirror-retention.cmd",
            "cat cognitivesystems/HomeAssistant/tools/deploy-to-haos.ps1",
            "git log --oneline -- tools/push-dashboard.ps1 tools/guarded-apply.ps1",
            "gh workflow run drift-check.yml --ref dev",
            "ssh host-a uptime",
        ]
        root = REPO_ROOT / "workspace" / ".claude" / "settings.json"
        desks = [REPO_ROOT / "workspace" / "domains" / d / ".claude" / "settings.json" for d in self.domains]
        for path in [root, *desks]:
            permissions = json.loads(path.read_text(encoding="utf-8"))["permissions"]
            deny = permissions["deny"]
            self.assertEqual(len(deny), len(set(deny)), f"{path}: a deny rule is there twice")
            missing = {"PowerShell" + item[4:] for item in deny if item.startswith("Bash(")} - set(deny)
            self.assertFalse(missing, f"{path}: Bash deny without a PowerShell twin: {sorted(missing)}")
            for shell in ("Bash", "PowerShell"):
                for command in writes:
                    with self.subTest(settings=str(path.relative_to(REPO_ROOT)), shell=shell, command=command):
                        self.assertTrue(any(rule_matches(rule, shell, command) for rule in deny))
        permissions = json.loads(root.read_text(encoding="utf-8"))["permissions"]
        for shell in ("Bash", "PowerShell"):
            for command in reads_at_the_root:
                with self.subTest(settings="root", shell=shell, command=command):
                    hits = [r for kind in ("deny", "ask") for r in permissions.get(kind, []) if rule_matches(r, shell, command)]
                    self.assertEqual(hits, [])

    def test_domain_desk_agents_have_valid_frontmatter(self) -> None:
        mutating = {"Edit", "Write", "NotebookEdit"}
        read_only_desk_agents = {"infra-lead", "infra-inspector", "pack-integrator", "apps-lead"}
        for domain_id in self.domains:
            agents_dir = REPO_ROOT / "workspace" / "domains" / domain_id / ".claude" / "agents"
            for agent in sorted(agents_dir.glob("*.md")) if agents_dir.is_dir() else []:
                text = agent.read_text(encoding="utf-8").replace("\r\n", "\n")
                self.assertTrue(text.startswith("---\n"), agent.name)
                front = text.split("\n---\n", 1)[0].splitlines()[1:]
                fields = {line.split(":", 1)[0]: line.split(":", 1)[1].strip() for line in front if ":" in line}
                for key in ("name", "description", "tools", "model"):
                    self.assertIn(key, fields, f"{agent.name}: missing {key}")
                self.assertEqual(fields["name"], agent.stem)
                if agent.stem in read_only_desk_agents:
                    tools = {t.strip() for t in fields["tools"].split(",")}
                    self.assertFalse(tools & mutating, f"{agent.name}: read-only desk agent has mutating tools {tools & mutating}")

    def test_desk_agents_are_registered_and_exist_on_disk(self) -> None:
        org_agents = {a["name"] for a in self.registry["org_agents"]}
        seen: set[str] = set()
        for domain_id, domain in self.domains.items():
            agents_dir = REPO_ROOT / "workspace" / "domains" / domain_id / ".claude" / "agents"
            on_disk = {p.stem for p in agents_dir.glob("*.md")} if agents_dir.is_dir() else set()
            registered = {a["name"] for a in domain.get("desk_agents", [])}
            self.assertEqual(registered, on_disk, f"{domain_id}: desk_agents does not match the desk's agent files")
            self.assertFalse(registered & org_agents, f"{domain_id}: desk agent shadows an org agent")
            self.assertFalse(registered & seen, f"{domain_id}: desk agent registered on two desks")
            seen |= registered

    def test_desk_commands_are_registered_and_exist_on_disk(self) -> None:
        org_commands = {c["name"] for c in self.registry["org_commands"]}
        for domain_id, domain in self.domains.items():
            commands_dir = REPO_ROOT / "workspace" / "domains" / domain_id / ".claude" / "commands"
            on_disk = {f"/{p.stem}" for p in commands_dir.glob("*.md")} if commands_dir.is_dir() else set()
            registered = {c["name"] for c in domain.get("desk_commands", [])}
            self.assertEqual(registered, on_disk, f"{domain_id}: desk_commands does not match the desk's command files")
            self.assertFalse(registered & org_commands, f"{domain_id}: desk command collides with an org command")
            desk_agents = {a["name"] for a in domain.get("desk_agents", [])}
            for command in domain.get("desk_commands", []):
                self.assertIn(command["owner"], desk_agents, f"{domain_id}: {command['name']} owner is not a desk agent")

    def test_platform_only_agents_and_commands_live_on_the_platform_desk(self) -> None:
        org_agents = {a["name"] for a in self.registry["org_agents"]}
        root_commands = {f"/{p.stem}" for p in (REPO_ROOT / "workspace" / ".claude" / "commands").glob("*.md")}
        for name in ("platform-engineer",):
            self.assertNotIn(name, org_agents)
            self.assertFalse((REPO_ROOT / "workspace" / ".claude" / "agents" / f"{name}.md").exists())
            self.assertTrue((REPO_ROOT / "workspace" / "domains" / "platform" / ".claude" / "agents" / f"{name}.md").is_file())
        platform_commands = {c["name"] for c in self.domains["platform"].get("desk_commands", [])}
        self.assertEqual(platform_commands, {"/sync-workspace", "/clean-workspace"})
        self.assertFalse(platform_commands & root_commands)

    def test_domain_desk_content_has_no_addresses_or_key_material(self) -> None:
        # .github is public: desk content carries generic rules only, never live-system facts.
        ipv4 = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
        private_key = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
        files = [p for p in (REPO_ROOT / "workspace" / "domains").rglob("*") if p.is_file()]
        self.assertTrue(files)
        for path in files:
            text = path.read_text(encoding="utf-8")
            rel = path.relative_to(REPO_ROOT)
            self.assertIsNone(ipv4.search(text), f"{rel}: contains an IPv4 address")
            self.assertIsNone(private_key.search(text), f"{rel}: contains private key material")


class SyntheticDomainTests(unittest.TestCase):
    def setUp(self) -> None:
        self.teams = {"automationnexus-a", "automationnexus-b"}
        self.repos: dict[str, dict[str, Any]] = {
            "r1": {"repo": "r1", "owning_team": "automationnexus-a", "domain": "d1"},
            "r2": {"repo": "r2", "owning_team": "automationnexus-b", "domain": "d2"},
        }
        self.registry: dict[str, Any] = {
            "domains": [
                {"id": "d1", "title": "D1", "owning_team": "automationnexus-a", "purpose": "p", "repos": ["r1"], "desk": "workspace/domains/d1/"},
                {"id": "d2", "title": "D2", "owning_team": "automationnexus-b", "purpose": "p", "repos": ["r2"], "desk": "workspace/domains/d2/"},
            ],
        }
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.desk_root = Path(tmp.name)

    def run_check(
        self,
        registry: dict[str, Any] | None = None,
        repos: dict[str, dict[str, Any]] | None = None,
        org_agents: dict[str, Any] | None = None,
        org_commands: set[str] | None = None,
    ) -> Any:
        report = VALIDATOR.Report()
        VALIDATOR.check_domains(
            registry if registry is not None else self.registry,
            self.teams,
            repos if repos is not None else self.repos,
            report,
            desk_root=self.desk_root,
            org_agents=org_agents,
            org_commands=org_commands,
        )
        return report

    def test_valid_desk_agent_and_command_registration(self) -> None:
        self.registry["domains"][0]["desk_agents"] = [
            {"name": "d1-lead", "model": "sonnet", "role": "r", "mutation_class": "read-only"},
        ]
        self.registry["domains"][0]["desk_commands"] = [
            {"name": "/desk-run", "owner": "d1-lead", "confirmation_class": "read-only", "entry_conditions": "e", "outputs": ["o"]},
        ]
        self.assertEqual(messages(self.run_check(), "ERROR"), [])

    def test_desk_command_owner_must_be_a_desk_agent(self) -> None:
        self.registry["domains"][0]["desk_commands"] = [
            {"name": "/desk-run", "owner": "nobody", "confirmation_class": "read-only", "entry_conditions": "e", "outputs": ["o"]},
        ]
        self.assertTrue(any_contains(messages(self.run_check(), "ERROR"), "is not a desk agent of the d1 desk"))

    def test_desk_agent_cannot_shadow_an_org_agent(self) -> None:
        self.registry["domains"][0]["desk_agents"] = [
            {"name": "chief-architect", "model": "sonnet", "role": "r", "mutation_class": "read-only"},
        ]
        self.assertTrue(any_contains(messages(self.run_check(org_agents={"chief-architect": {}}), "ERROR"), "must not shadow an org agent"))

    def test_desk_agent_registered_on_two_desks_is_an_error(self) -> None:
        agent = {"name": "shared-lead", "model": "sonnet", "role": "r", "mutation_class": "read-only"}
        self.registry["domains"][0]["desk_agents"] = [agent]
        self.registry["domains"][1]["desk_agents"] = [agent]
        self.assertTrue(any_contains(messages(self.run_check(), "ERROR"), "already registered on the d1 desk"))

    def test_desk_command_colliding_with_an_org_command_is_an_error(self) -> None:
        self.registry["domains"][0]["desk_agents"] = [
            {"name": "d1-lead", "model": "sonnet", "role": "r", "mutation_class": "read-only"},
        ]
        self.registry["domains"][0]["desk_commands"] = [
            {"name": "/dispatch", "owner": "d1-lead", "confirmation_class": "read-only", "entry_conditions": "e", "outputs": ["o"]},
        ]
        self.assertTrue(any_contains(messages(self.run_check(org_commands={"/dispatch"}), "ERROR"), "is also an org command"))

    def test_valid_registry_has_no_errors(self) -> None:
        self.assertEqual(messages(self.run_check(), "ERROR"), [])

    def test_missing_desk_directory_is_only_a_warning(self) -> None:
        report = self.run_check()
        self.assertEqual(len(messages(report, "WARN")), 2)
        self.assertTrue(any_contains(messages(report, "WARN"), "desk directory"))

    def test_existing_desk_directory_clears_the_warning(self) -> None:
        for domain_id in ("d1", "d2"):
            (self.desk_root / "workspace" / "domains" / domain_id).mkdir(parents=True)
        self.assertEqual(messages(self.run_check(), "WARN"), [])

    def test_repo_in_no_domain(self) -> None:
        self.repos["r3"] = {"repo": "r3", "owning_team": "automationnexus-a", "domain": "d1"}
        errors = messages(self.run_check(), "ERROR")
        self.assertTrue(any_contains(errors, "'r3' is not listed under any domain"))

    def test_repo_in_two_domains(self) -> None:
        registry = copy.deepcopy(self.registry)
        registry["domains"][1]["repos"].append("r1")
        errors = messages(self.run_check(registry), "ERROR")
        self.assertTrue(any_contains(errors, "'r1' is listed under more than one domain"))

    def test_domain_lists_unknown_repo(self) -> None:
        registry = copy.deepcopy(self.registry)
        registry["domains"][0]["repos"].append("ghost")
        errors = messages(self.run_check(registry), "ERROR")
        self.assertTrue(any_contains(errors, "'ghost' is not declared under repositories"))

    def test_domain_lists_repo_twice(self) -> None:
        registry = copy.deepcopy(self.registry)
        registry["domains"][0]["repos"].append("r1")
        errors = messages(self.run_check(registry), "ERROR")
        self.assertTrue(any_contains(errors, "'r1' is listed twice"))

    def test_unknown_owning_team(self) -> None:
        registry = copy.deepcopy(self.registry)
        registry["domains"][0]["owning_team"] = "automationnexus-nope"
        errors = messages(self.run_check(registry), "ERROR")
        self.assertTrue(any_contains(errors, "'automationnexus-nope' is not a known human team"))

    def test_repo_team_differs_from_domain_team(self) -> None:
        repos = copy.deepcopy(self.repos)
        repos["r1"]["owning_team"] = "automationnexus-b"
        errors = messages(self.run_check(repos=repos), "ERROR")
        self.assertTrue(any_contains(errors, "differs from the domain owning_team"))

    def test_duplicate_domain_id(self) -> None:
        registry = copy.deepcopy(self.registry)
        registry["domains"][1]["id"] = "d1"
        errors = messages(self.run_check(registry), "ERROR")
        self.assertTrue(any_contains(errors, "duplicate domain id 'd1'"))

    def test_invalid_domain_id(self) -> None:
        registry = copy.deepcopy(self.registry)
        registry["domains"][0]["id"] = "Bad_ID"
        errors = messages(self.run_check(registry), "ERROR")
        self.assertTrue(any_contains(errors, "id is missing or invalid"))

    def test_wrong_desk_path(self) -> None:
        registry = copy.deepcopy(self.registry)
        registry["domains"][0]["desk"] = "workspace/elsewhere/d1/"
        errors = messages(self.run_check(registry), "ERROR")
        self.assertTrue(any_contains(errors, "desk must be 'workspace/domains/d1/'"))

    def test_repo_domain_field_disagrees_with_listing(self) -> None:
        repos = copy.deepcopy(self.repos)
        repos["r1"]["domain"] = "d2"
        errors = messages(self.run_check(repos=repos), "ERROR")
        self.assertTrue(any_contains(errors, "disagrees with the domain that lists it"))

    def test_repo_domain_field_names_unknown_domain(self) -> None:
        repos = copy.deepcopy(self.repos)
        repos["r1"]["domain"] = "nowhere"
        errors = messages(self.run_check(repos=repos), "ERROR")
        self.assertTrue(any_contains(errors, "'nowhere' is not a declared domain"))

    def test_empty_repo_list(self) -> None:
        registry = copy.deepcopy(self.registry)
        registry["domains"][0]["repos"] = []
        errors = messages(self.run_check(registry), "ERROR")
        self.assertTrue(any_contains(errors, "repos must be a non-empty list"))

    def test_missing_required_key(self) -> None:
        registry = copy.deepcopy(self.registry)
        del registry["domains"][0]["purpose"]
        errors = messages(self.run_check(registry), "ERROR")
        self.assertTrue(any_contains(errors, "missing required key 'purpose'"))

    def test_missing_domains_key_does_not_cascade(self) -> None:
        # check_top_level reports the missing key; check_domains must not pile on.
        report = self.run_check(registry={})
        self.assertEqual(report.findings, [])

    def test_domains_not_a_list(self) -> None:
        errors = messages(self.run_check(registry={"domains": {"id": "d1"}}), "ERROR")
        self.assertTrue(any_contains(errors, "'domains' must be a non-empty list"))

    def test_repository_requires_domain_key(self) -> None:
        repo = {
            "repo": "r1", "class": "full", "default_branch": "dev", "branch_flow": "x", "team_policy": "full-core",
            "dev_only_files": True, "sync_role": "consumer", "owning_team": "automationnexus-a", "state": "active",
            "domain_agents": ["a"],
        }
        report = VALIDATOR.Report()
        VALIDATOR.check_repositories({"repositories": [repo]}, self.teams, report)
        self.assertTrue(any_contains(messages(report, "ERROR"), "missing required key 'domain'"))

    def test_top_level_requires_domains_key(self) -> None:
        report = VALIDATOR.Report()
        VALIDATOR.check_top_level({"schema_version": 1}, report)
        self.assertTrue(any_contains(messages(report, "ERROR"), "missing required key 'domains'"))

    # -- unhashable / null values must be validation errors, never a crash --

    def test_list_valued_domain_id_is_an_error_not_a_crash(self) -> None:
        registry = copy.deepcopy(self.registry)
        registry["domains"][0]["id"] = ["d1"]
        errors = messages(self.run_check(registry), "ERROR")
        self.assertEqual(len(errors), 1, errors)
        self.assertTrue(any_contains(errors, "id is missing or invalid"))

    def test_null_domain_id_gives_one_clear_error(self) -> None:
        registry = copy.deepcopy(self.registry)
        registry["domains"][0]["id"] = None
        errors = messages(self.run_check(registry), "ERROR")
        self.assertEqual(len(errors), 1, errors)
        self.assertTrue(any_contains(errors, "id is missing or invalid"))

    def test_missing_domain_id_gives_one_clear_error_without_cascade(self) -> None:
        # r1 is listed by the id-less entry and r1.domain names the missing id:
        # that must not add "not listed" / "not a declared domain" / "disagrees" errors.
        registry = copy.deepcopy(self.registry)
        del registry["domains"][0]["id"]
        errors = messages(self.run_check(registry), "ERROR")
        self.assertEqual(len(errors), 1, errors)
        self.assertTrue(any_contains(errors, "id is missing or invalid"))
        self.assertTrue(any_contains(errors, "'D1'"))  # identified by its title

    def test_dict_valued_domain_id_is_an_error_not_a_crash(self) -> None:
        registry = copy.deepcopy(self.registry)
        registry["domains"][1]["id"] = {"x": 1}
        errors = messages(self.run_check(registry), "ERROR")
        self.assertTrue(any_contains(errors, "id is missing or invalid"))

    def test_list_valued_domain_owning_team_is_an_error_not_a_crash(self) -> None:
        registry = copy.deepcopy(self.registry)
        registry["domains"][0]["owning_team"] = ["automationnexus-a"]
        errors = messages(self.run_check(registry), "ERROR")
        self.assertTrue(any_contains(errors, "is not a known human team"))

    def test_list_valued_repo_domain_is_an_error_not_a_crash(self) -> None:
        repos = copy.deepcopy(self.repos)
        repos["r1"]["domain"] = ["d1"]
        errors = messages(self.run_check(repos=repos), "ERROR")
        self.assertTrue(any_contains(errors, "domain must be a non-empty string"))

    def test_null_repo_domain_is_an_error(self) -> None:
        repos = copy.deepcopy(self.repos)
        repos["r1"]["domain"] = None
        errors = messages(self.run_check(repos=repos), "ERROR")
        self.assertTrue(any_contains(errors, "repo 'r1': domain must be a non-empty string"))

    def test_empty_repo_domain_is_an_error(self) -> None:
        repos = copy.deepcopy(self.repos)
        repos["r1"]["domain"] = ""
        errors = messages(self.run_check(repos=repos), "ERROR")
        self.assertTrue(any_contains(errors, "repo 'r1': domain must be a non-empty string"))

    def test_missing_repo_domain_key_is_reported_once_by_check_repositories(self) -> None:
        repos = copy.deepcopy(self.repos)
        del repos["r1"]["domain"]
        self.assertEqual(messages(self.run_check(repos=repos), "ERROR"), [])

    def test_null_repo_domain_is_an_error_end_to_end(self) -> None:
        registry = copy.deepcopy(self.registry)
        registry["repositories"] = [self.full_repo("r1", domain=None), self.full_repo("r2", team="automationnexus-b", domain="d2")]
        report = VALIDATOR.Report()
        repos = VALIDATOR.check_repositories(registry, self.teams, report)
        VALIDATOR.check_domains(registry, self.teams, repos, report, desk_root=self.desk_root)
        self.assertTrue(any_contains(messages(report, "ERROR"), "repo 'r1': domain must be a non-empty string"))

    @staticmethod
    def full_repo(name: str, team: str = "automationnexus-a", **overrides: Any) -> dict[str, Any]:
        repo: dict[str, Any] = {
            "repo": name, "class": "full", "default_branch": "dev", "branch_flow": "x", "team_policy": "full-core",
            "dev_only_files": True, "sync_role": "consumer", "domain": "d1", "owning_team": team, "state": "active",
            "domain_agents": ["a"],
        }
        repo.update(overrides)
        return repo

    def check_repo_report(self, **overrides: Any) -> Any:
        report = VALIDATOR.Report()
        VALIDATOR.check_repositories({"repositories": [self.full_repo("r1", **overrides)]}, self.teams, report)
        return report

    def test_repositories_valid_baseline_has_no_errors(self) -> None:
        self.assertEqual(messages(self.check_repo_report(), "ERROR"), [])

    def test_repositories_list_valued_owning_team_is_an_error_not_a_crash(self) -> None:
        errors = messages(self.check_repo_report(owning_team=["automationnexus-a"]), "ERROR")
        self.assertTrue(any_contains(errors, "is not a known human team"))

    def test_repositories_list_valued_enums_are_errors_not_crashes(self) -> None:
        for field, needle in (
            ("state", "invalid state"),
            ("class", "invalid class"),
            ("team_policy", "invalid team_policy"),
            ("sync_role", "invalid sync_role"),
        ):
            with self.subTest(field=field):
                errors = messages(self.check_repo_report(**{field: ["x"]}), "ERROR")
                self.assertTrue(any_contains(errors, needle), errors)

    def test_repositories_list_valued_name_is_an_error_not_a_crash(self) -> None:
        errors = messages(self.check_repo_report(repo=["r1"]), "ERROR")
        self.assertTrue(any_contains(errors, "repo name ['r1'] must be a string"))

    def test_exceptions_list_valued_owner_and_id_are_errors_not_crashes(self) -> None:
        report = VALIDATOR.Report()
        exceptions = [
            {"id": "e1", "description": "d", "owner": ["automationnexus-a"], "review_trigger": "t"},
            {"id": ["e2"], "description": "d", "owner": "automationnexus-a", "review_trigger": "t"},
        ]
        VALIDATOR.check_exceptions({"exceptions": exceptions}, self.teams, report)
        errors = messages(report, "ERROR")
        self.assertTrue(any_contains(errors, "is not a known human team"))
        self.assertTrue(any_contains(errors, "must be a string"))


class SyntheticExternalDependencyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.teams = {"automationnexus-a"}
        self.domains = {"d1": {}, "d2": {}}
        self.dep: dict[str, Any] = {
            "id": "image", "repo": "someone/Thing", "visibility": "public", "maintained_by": "someone",
            "purpose": "p", "consumed_by": ["d1"], "owning_team": "automationnexus-a", "state": "active",
            "review_trigger": "t",
        }

    def run_check(self, *deps: dict[str, Any]) -> Any:
        report = VALIDATOR.Report()
        VALIDATOR.check_external_dependencies({"external_dependencies": list(deps)}, self.teams, self.domains, report)
        return report

    def test_valid_dependency(self) -> None:
        self.assertEqual(messages(self.run_check(self.dep), "ERROR"), [])

    def test_section_is_optional(self) -> None:
        report = VALIDATOR.Report()
        VALIDATOR.check_external_dependencies({}, self.teams, self.domains, report)
        self.assertEqual(report.findings, [])

    def test_duplicate_id(self) -> None:
        errors = messages(self.run_check(self.dep, copy.deepcopy(self.dep)), "ERROR")
        self.assertTrue(any_contains(errors, "duplicate id 'image'"))

    def test_bad_repo_format(self) -> None:
        dep = {**self.dep, "repo": "no-slash"}
        self.assertTrue(any_contains(messages(self.run_check(dep), "ERROR"), "must look like <account>/<name>"))

    def test_bad_visibility(self) -> None:
        dep = {**self.dep, "visibility": "internal"}
        self.assertTrue(any_contains(messages(self.run_check(dep), "ERROR"), "visibility must be"))

    def test_unknown_consumer_domain(self) -> None:
        dep = {**self.dep, "consumed_by": ["d1", "d9"]}
        self.assertTrue(any_contains(messages(self.run_check(dep), "ERROR"), "'d9' is not a declared domain"))

    def test_unknown_owning_team(self) -> None:
        dep = {**self.dep, "owning_team": "automationnexus-zzz"}
        self.assertTrue(any_contains(messages(self.run_check(dep), "ERROR"), "not a known human team"))

    def test_invalid_state(self) -> None:
        dep = {**self.dep, "state": "maybe"}
        self.assertTrue(any_contains(messages(self.run_check(dep), "ERROR"), "invalid state"))

    def test_missing_required_key(self) -> None:
        dep = {k: v for k, v in self.dep.items() if k != "review_trigger"}
        self.assertTrue(any_contains(messages(self.run_check(dep), "ERROR"), "missing required key 'review_trigger'"))

    # -- unhashable values must be validation errors, never a crash --

    def test_list_valued_id_is_an_error_not_a_crash(self) -> None:
        dep = {**self.dep, "id": ["image"]}
        self.assertTrue(any_contains(messages(self.run_check(dep), "ERROR"), "id ['image'] must be a non-empty string"))

    def test_list_valued_consumed_by_entry_is_an_error_not_a_crash(self) -> None:
        dep = {**self.dep, "consumed_by": ["d1", ["d2"]]}
        self.assertTrue(any_contains(messages(self.run_check(dep), "ERROR"), "is not a declared domain"))

    def test_dict_valued_consumed_by_entry_is_an_error_not_a_crash(self) -> None:
        dep = {**self.dep, "consumed_by": [{"d1": 1}]}
        self.assertTrue(any_contains(messages(self.run_check(dep), "ERROR"), "is not a declared domain"))

    def test_list_valued_owning_team_is_an_error_not_a_crash(self) -> None:
        dep = {**self.dep, "owning_team": ["automationnexus-a"]}
        self.assertTrue(any_contains(messages(self.run_check(dep), "ERROR"), "not a known human team"))

    def test_list_valued_state_and_visibility_are_errors_not_crashes(self) -> None:
        dep = {**self.dep, "state": ["active"], "visibility": ["public"]}
        errors = messages(self.run_check(dep), "ERROR")
        self.assertTrue(any_contains(errors, "invalid state"))
        self.assertTrue(any_contains(errors, "visibility must be"))

    def test_list_valued_repo_is_an_error_not_a_crash(self) -> None:
        dep = {**self.dep, "repo": ["someone/Thing"]}
        self.assertTrue(any_contains(messages(self.run_check(dep), "ERROR"), "must look like <account>/<name>"))


if __name__ == "__main__":
    unittest.main()
