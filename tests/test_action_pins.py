"""Every third-party action in the shared workflows is pinned to a full commit SHA.

A moving tag (`@v6`) lets an upstream release, or a hijacked tag, change what runs in
every consumer repo's CI with its CI-Bot token. The rule: `uses: owner/repo[/path]@<40 hex>`
followed by a `# vX.Y.Z` comment naming the release. Local (`./...`) references, this
repo's own reusable workflows/composite actions (`automationnexus/.github/...`, any case)
and `docker://` image references are exempt: the first two are versioned by the org's `v1`
tag, and a Docker image is addressed by its own immutable digest when pinned. Dependabot
keeps the pins fresh (`.github/dependabot.yml`).
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

ROOT = Path(__file__).resolve().parents[1]
GITHUB = ROOT / ".github"

# Block style with a line number: `uses: ref # comment`, optionally written as a list item,
# with the key or the value quoted (`"uses": "ref"`).
USES_LINE = re.compile(
    r"""^\s*(?:-\s+)?["']?uses["']?\s*:\s*(?P<q>["']?)(?P<ref>[^\s#'"]+)(?P=q)\s*(?P<comment>#.*)?$"""
)
# Flow style on one line: `- { uses: ref }`, possibly with other keys around it.
FLOW_USES = re.compile(r"""(?:^|[,{]\s*)["']?uses["']?\s*:\s*(?P<q>["']?)(?P<ref>[^\s#'"},]+)(?P=q)""")
PINNED = re.compile(r"^[\w.-]+/[\w.-]+(?:/[\w./-]+)?@[0-9a-fA-F]{40}$")
VERSION_COMMENT = re.compile(r"^#\s*v\d+\.\d")


def action_files() -> list[Path]:
    files = sorted((GITHUB / "workflows").glob("*.yml")) + sorted((GITHUB / "workflows").glob("*.yaml"))
    actions = GITHUB / "actions"
    if actions.is_dir():
        files += sorted(actions.rglob("action.yml")) + sorted(actions.rglob("action.yaml"))
    return files


def is_exempt(ref: str) -> bool:
    if ref.lower().startswith("docker://"):
        return True
    return ref.startswith("./") or ref.lower().startswith("automationnexus/.github/")


def _check(rel: str, number: int, ref: str, comment: str) -> list[str]:
    if not PINNED.match(ref):
        return [f"{rel}:{number}: {ref} is not pinned to a 40-character commit SHA"]
    if not VERSION_COMMENT.match(comment):
        return [f"{rel}:{number}: {ref} needs a trailing `# vX.Y.Z` version comment"]
    return []


def violations(paths: list[Path] | None = None) -> list[str]:
    found: list[str] = []
    for path in action_files() if paths is None else paths:
        try:
            rel = path.relative_to(ROOT).as_posix()
        except ValueError:
            rel = path.as_posix()
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            match = USES_LINE.match(line)
            if match:
                ref, comment = match["ref"], match["comment"] or ""
                if not is_exempt(ref):
                    found.extend(_check(rel, number, ref, comment))
                continue
            for flow in FLOW_USES.finditer(line):
                if not is_exempt(flow["ref"]):
                    found.extend(_check(rel, number, flow["ref"], ""))
    return found


class ActionPinTests(unittest.TestCase):
    def test_third_party_actions_are_sha_pinned_with_version_comment(self) -> None:
        bad = violations()
        self.assertFalse(bad, "unpinned third-party actions:\n" + "\n".join(bad))

    def test_scan_finds_the_shared_workflows(self) -> None:
        # Guards against the walk silently matching nothing.
        files = {p.name for p in action_files()}
        self.assertIn("ci.yml", files)
        self.assertIn("action.yml", files)

    def test_checker_flags_tags_and_missing_comments(self) -> None:
        self.assertFalse(PINNED.match("actions/checkout@v6"))
        self.assertFalse(PINNED.match("actions/checkout@" + "a" * 39))
        self.assertTrue(PINNED.match("github/codeql-action/analyze@" + "a" * 40))
        self.assertTrue(PINNED.match("actions/checkout@" + "A" * 40))
        self.assertTrue(is_exempt("AutomationNexus/.github/.github/workflows/ci.yml@v1"))
        self.assertTrue(is_exempt("./.github/workflows/semgrep.yml"))
        self.assertTrue(is_exempt("docker://alpine:3.19"))
        self.assertFalse(is_exempt("automationnexus/other/.github/workflows/ci.yml@v1"))
        self.assertTrue(VERSION_COMMENT.match("# v6.1.0"))
        self.assertTrue(VERSION_COMMENT.match("# v0.36.0-9-gc07df6f"))
        self.assertFalse(VERSION_COMMENT.match("# v6"))

    def test_checker_reads_quoted_and_flow_style_references(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "wf.yml"
            path.write_text(
                'jobs:\n'
                '  a:\n'
                '    steps:\n'
                '      - uses: "actions/checkout@v6"\n'
                '      - { uses: s4u/setup-maven-action@v1 }\n'
                '      - uses: docker://alpine:3.19\n'
                '      - uses: ./.github/actions/local\n',
                encoding="utf-8",
            )
            bad = violations([path])
        self.assertEqual(len(bad), 2, bad)
        self.assertTrue(any("actions/checkout@v6" in item for item in bad), bad)
        self.assertTrue(any("s4u/setup-maven-action@v1" in item for item in bad), bad)


class DependabotTests(unittest.TestCase):
    def setUp(self) -> None:
        path = GITHUB / "dependabot.yml"
        self.assertTrue(path.is_file(), ".github/dependabot.yml is missing")
        self.config = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.entries = [
            u for u in self.config.get("updates", []) if u.get("package-ecosystem") == "github-actions"
        ]

    def test_covers_github_actions(self) -> None:
        self.assertEqual(self.config.get("version"), 2)
        self.assertEqual(len(self.entries), 1, "expected exactly one github-actions update entry")
        self.assertEqual(self.entries[0]["schedule"]["interval"], "weekly")

    def test_covers_workflows_and_every_composite_action_directory(self) -> None:
        directories = set(self.entries[0].get("directories", []))
        self.assertIn("/", directories)
        actions = GITHUB / "actions"
        composites = sorted(actions.rglob("action.yml")) + sorted(actions.rglob("action.yaml"))
        for action in composites:
            self.assertIn("/" + action.parent.relative_to(ROOT).as_posix(), directories)

    def test_groups_all_updates_into_one_pull_request(self) -> None:
        groups = self.entries[0].get("groups") or {}
        self.assertEqual(len(groups), 1)
        self.assertEqual(next(iter(groups.values()))["patterns"], ["*"])
        self.assertEqual(self.entries[0]["commit-message"]["prefix"], "chore(deps)")


if __name__ == "__main__":
    unittest.main()
