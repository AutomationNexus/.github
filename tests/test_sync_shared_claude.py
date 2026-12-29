"""scripts/sync-shared-claude.sh must not throw away text a repo wrote itself, and must only
spread what is merged.

The script runs from a throwaway copy of this repo with its own "origin"; `gh` is a stand-in
that clones a local bare repo and writes down the pull requests it was asked to open.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import test_domain_layout as layout

SCRIPT = layout.ROOT / "scripts" / "sync-shared-claude.sh"
SHARED_DIR = "templates/_shared/.claude"
FILES = (
    "agents/architect.md", "agents/qa-gatekeeper.md", "agents/reviewer.md", "agents/security-auditor.md",
    "commands/execute.md", "commands/qa.md", "commands/prepush.md", "commands/release.md",
)
MARKER = "<!-- repo-specific -->"
IDENT = ("-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false")

GH = """#!/usr/bin/env bash
case "$1 $2" in
  "repo clone") exec git clone --quiet "$FAKE_REMOTES/${3#*/}.git" "$4" ;;
  "pr list") echo false ;;
  "pr create") echo "$4" >> "$FAKE_REMOTES/pull-requests" ;;
  *) echo "unexpected gh call: $*" >&2; exit 1 ;;
esac
"""


def shared_text(rel: str, version: int) -> str:
    return f"---\ndescription: shared words for {rel}\n---\nrules of version {version}\nlast rule\n{MARKER}\n"


def repo_text(rel: str, version: int, own: str = "") -> str:
    """The same file in a repo: own description, own part below the marker, OWN above it."""
    text = shared_text(rel, version).replace("shared words for", "words of the repo for")
    return text.replace("last rule\n", f"{own}last rule\n") + "part of the repo\n"


@unittest.skipUnless(layout.BASH and layout.GIT, "bash and git are required")
class SyncSharedClaudeTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.remotes = self.base / "remotes"
        self.hub = self.base / "hub"
        layout.write(self.base / "bin" / "gh", GH).chmod(0o755)
        (self.hub / "scripts").mkdir(parents=True)
        shutil.copy(SCRIPT, self.hub / "scripts" / SCRIPT.name)
        self.new_repo(self.hub, "hub", "master")
        for version in (1, 2, 3):
            self.commit(self.hub, {f"{SHARED_DIR}/{rel}": shared_text(rel, version) for rel in FILES})
        self.git(self.hub, "push", "-q", "origin", "master")

    def git(self, cwd: Path, *args: str) -> str:
        return layout.git(cwd, *IDENT, *args).stdout

    def new_repo(self, path: Path, name: str, branch: str) -> None:
        path.mkdir(parents=True, exist_ok=True)
        self.git(self.base, "init", "-q", "--bare", "-b", branch, str(self.remotes / f"{name}.git"))
        self.git(path, "init", "-q", "-b", branch)
        self.git(path, "remote", "add", "origin", (self.remotes / f"{name}.git").as_posix())

    def commit(self, repo: Path, files: dict[str, str]) -> None:
        for name, text in files.items():
            layout.write(repo / name, text)
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "-m", "change")

    def add_target(self, name: str, version: int, own: dict[str, str] | None = None) -> None:
        clone = self.base / "clones" / name
        self.new_repo(clone, name, "dev")
        self.commit(clone, {f".claude/{rel}": repo_text(rel, version, (own or {}).get(rel, "")) for rel in FILES})
        self.git(clone, "push", "-q", "origin", "dev")

    def sync(self, *args: str) -> subprocess.CompletedProcess[str]:
        env = layout.tool_env(self.base, self.base / "home")
        env["PATH"] = f"{self.base / 'bin'}{layout.os.pathsep}{env['PATH']}"
        env["FAKE_REMOTES"] = self.remotes.as_posix()
        return layout.run_bash(env, self.hub / "scripts" / SCRIPT.name, *args, cwd=self.base)

    def pushed(self, name: str, rel: str) -> str | None:
        """REL on the sync branch of repo NAME, None when no such branch was pushed."""
        bare = self.remotes / f"{name}.git"
        branches = self.git(bare, "for-each-ref", "--format=%(refname)", "refs/heads").split()
        sync = [b for b in branches if "sync-shared-claude" in b]
        return self.git(bare, "show", f"{sync[0]}:.claude/{rel}") if sync else None

    def assert_nothing_synced(self, name: str) -> None:
        self.assertIsNone(self.pushed(name, FILES[0]))
        self.assertFalse((self.remotes / "pull-requests").exists())

    def test_an_unchanged_earlier_version_is_brought_up_to_date(self) -> None:
        for version, name in ((1, "Uploadarr"), (2, "Memberarr")):
            with self.subTest(version=version):
                self.add_target(name, version)
                res = self.sync(name)
                self.assertEqual(res.returncode, 0, res.stderr)
                for rel in FILES:
                    self.assertEqual(self.pushed(name, rel), repo_text(rel, 3))

    def test_a_repo_that_is_up_to_date_gets_no_branch(self) -> None:
        self.add_target("Uploadarr", 3)
        res = self.sync("Uploadarr")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("already in sync", res.stdout)
        self.assert_nothing_synced("Uploadarr")

    def test_own_text_above_the_marker_stops_the_repo_and_is_printed(self) -> None:
        self.add_target("Uploadarr", 2, {FILES[4]: "never touch the old database\n"})
        res = self.sync("Uploadarr")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn(f".claude/{FILES[4]}: the text above the marker", res.stderr)
        # Compared with the closest version: only the own line, not the lines of other versions.
        lost = [line.strip() for line in res.stderr.splitlines() if "would" in line]
        self.assertEqual(lost, ["would be lost: never touch the old database"])
        self.assertIn("--replace-own-text Uploadarr", res.stderr)
        self.assert_nothing_synced("Uploadarr")

    def test_a_removed_shared_line_is_also_reported(self) -> None:
        self.add_target("Uploadarr", 2)
        clone = self.base / "clones" / "Uploadarr"
        self.commit(clone, {f".claude/{FILES[0]}": repo_text(FILES[0], 2).replace("last rule\n", "")})
        self.git(clone, "push", "-q", "origin", "dev")
        res = self.sync("Uploadarr")
        self.assertEqual(res.returncode, 1)
        self.assertIn("left out here, would come back: last rule", res.stderr)
        self.assert_nothing_synced("Uploadarr")

    def test_the_option_replaces_the_text_of_the_named_repo_only(self) -> None:
        own = {FILES[1]: "own line\n"}
        self.add_target("Uploadarr", 2, own)
        self.add_target("Memberarr", 2, own)
        res = self.sync("--replace-own-text", "Uploadarr", "Uploadarr", "Memberarr")
        self.assertEqual(res.returncode, 1)
        self.assertIn("Completed with failures: Memberarr", res.stderr)
        self.assertEqual(res.stderr.count("would be lost: own line"), 2)
        self.assertEqual(self.pushed("Uploadarr", FILES[1]), repo_text(FILES[1], 3))
        self.assertIsNone(self.pushed("Memberarr", FILES[1]))

    def test_a_wrong_option_is_refused(self) -> None:
        self.add_target("Uploadarr", 2)
        for args in (("--replace-own-text",), ("--replace-own-text", "Memberarr", "Uploadarr"),
                     ("--replace-own-text", "Nothing"), ("--replace", "Uploadarr")):
            with self.subTest(args=args):
                self.assertNotEqual(self.sync(*args).returncode, 0)
                self.assert_nothing_synced("Uploadarr")

    def assert_template_folder_refused(self, *names: str) -> None:
        self.add_target("Uploadarr", 1)
        res = self.sync("Uploadarr")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("is not what origin/master holds", res.stderr)
        for name in names:
            self.assertIn(f"{SHARED_DIR}/{name}", res.stderr)
        self.assert_nothing_synced("Uploadarr")

    def test_an_outdated_template_folder_is_refused(self) -> None:
        # origin/master moved on elsewhere; this checkout has not even fetched it yet.
        other = self.base / "other"
        self.git(self.base, "clone", "-q", (self.remotes / "hub.git").as_posix(), str(other))
        self.commit(other, {f"{SHARED_DIR}/{FILES[2]}": shared_text(FILES[2], 4)})
        self.git(other, "push", "-q", "origin", "master")
        self.assert_template_folder_refused(FILES[2])

    def test_a_local_edit_and_a_new_file_in_the_template_folder_are_refused(self) -> None:
        layout.write(self.hub / SHARED_DIR / FILES[3], shared_text(FILES[3], 9))
        layout.write(self.hub / SHARED_DIR / "agents" / "new.md", "x\n")
        self.assert_template_folder_refused(FILES[3], "agents/new.md")

    def test_an_unmerged_commit_in_the_template_folder_is_refused(self) -> None:
        self.commit(self.hub, {f"{SHARED_DIR}/{FILES[5]}": shared_text(FILES[5], 9)})
        self.assert_template_folder_refused(FILES[5])

    def test_no_answer_from_origin_stops_the_run(self) -> None:
        self.add_target("Uploadarr", 1)
        self.git(self.hub, "remote", "set-url", "origin", (self.base / "gone.git").as_posix())
        res = self.sync("Uploadarr")
        self.assertEqual(res.returncode, 1)
        self.assertIn("cannot fetch origin/master", res.stderr)
        self.assert_nothing_synced("Uploadarr")


if __name__ == "__main__":
    unittest.main()
