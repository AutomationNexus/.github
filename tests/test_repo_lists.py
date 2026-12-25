"""The repos a scheduled workflow looks at are the active repos of governance/registry.yml."""

from __future__ import annotations

import re
import unittest

import yaml
from workflow_python import ROOT, load, python_block, steps

REGISTRY = yaml.safe_load((ROOT / "governance" / "registry.yml").read_text(encoding="utf-8"))
# A repo that waits for a last check is in use all the same.
ACTIVE = [r for r in REGISTRY["repositories"] if r["state"] in {"active", "needs-verification"}]
NAMES = sorted(r["repo"] for r in ACTIVE)


def repos(workflow: str) -> list[str]:
    return sorted(load(workflow)["env"]["REPOS"].split(","))


class RepoLists(unittest.TestCase):
    def test_board_workflows_have_every_repo(self):
        for workflow in ("org-project-sync.yml", "board-digest.yml"):
            with self.subTest(workflow):
                self.assertEqual(NAMES, repos(workflow))

    def test_the_health_check_has_every_repo(self):
        self.assertEqual(NAMES, repos("ci-health.yml"))

    def test_the_queue_check_has_every_private_repo(self):
        # ci-health.yml turns red when it takes a private repo for a public one or the
        # other way round, so its list of public repos is the one to compare with.
        block = python_block("ci-health.yml", "Build digest")
        public = set(re.findall(r'"([^"]+)"', re.search(r"^PUBLIC_REPOS = \{(.*)\}$", block, flags=re.MULTILINE).group(1)))
        self.assertEqual({".github", "MediaRefinery", "StackHull"}, public)
        self.assertEqual(sorted(set(NAMES) - public), repos("queue-check.yml"))

    def test_the_token_reaches_the_same_repos(self):
        workflows = [p.name for p in (ROOT / ".github" / "workflows").glob("*.yml") if "REPOS" in load(p.name).get("env", {})]
        self.assertEqual(4, len(workflows))
        for workflow in workflows:
            with self.subTest(workflow):
                (token,) = [s for s in steps(workflow) if s.get("id") == "app-token"]
                self.assertEqual("${{ env.REPOS }}", token["with"]["repositories"])

    def test_shared_agent_files_go_to_every_full_team(self):
        script = (ROOT / "scripts" / "sync-shared-claude.sh").read_text(encoding="utf-8")
        (targets,) = re.findall(r"^\s*TARGETS=\(([\w. ]+)\)$", script, flags=re.MULTILINE)
        self.assertEqual(sorted(r["repo"] for r in ACTIVE if r["team_policy"] == "full-core"), sorted(targets.split()))


if __name__ == "__main__":
    unittest.main()
