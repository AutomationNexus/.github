"""Hermetic fixture coverage for scripts/clean-workspace.sh.

The script is destructive by design, so the fixture proves the safety predicates
(dirty, active, outside-root, stale scan, unknown ID) actually stop deletion --
not just that the happy path removes things.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "clean-workspace.sh"

BASH = shutil.which("bash")
GIT = shutil.which("git")

ORG_URL = "https://github.com/AutomationNexus/.github.git"

DAY = 86400
OLD_DATE = "2026-10-01T12:00:00+00:00"   # far older than --active-days
NOW_DATE = "2026-12-06T12:00:00+00:00"   # recent


def git(cwd: Path, *args: str, check: bool = True, env: dict[str, str] | None = None):
    full_env = os.environ.copy()
    if env:
        full_env.update(env)
    return subprocess.run(
        ("git", *args), cwd=cwd, check=check, text=True, capture_output=True, env=full_env
    )


@unittest.skipUnless(BASH and GIT, "requires bash and git")
class CleanWorkspaceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.ws = self.base / "ws"
        self.ws.mkdir()
        self.home = self.base / "home"
        self.home.mkdir()
        self.prs = self.base / "prs.tsv"
        self.prs.write_text("")
        self.gh = self.base / "gh-fake"
        self.gh.write_text(
            "#!/usr/bin/env bash\n"
            'case "$1 $2" in\n'
            '  "auth status") exit 0 ;;\n'
            '  "api rate_limit") echo 5000 ;;\n'
            '  "pr list") cat "${FAKE_GH_PRS:-/dev/null}" ;;\n'
            "  *) exit 0 ;;\n"
            "esac\n"
        )
        self.gh.chmod(0o755)

        self.cs = self.make_clone("CognitiveSystems")
        self.make_clone("MediaRefinery")
        self.make_clone("Uploadarr")
        self.gh_clone = self.make_clone(".github")
        git(self.gh_clone, "remote", "set-url", "origin", ORG_URL)
        (self.ws / ".claude").mkdir()
        (self.ws / "CLAUDE.md").write_text("# workspace\n")

        self.merged_wt = self.ws / "CognitiveSystems-merged"
        self.pending_wt = self.ws / "CognitiveSystems-pending"
        self.dirty_wt = self.ws / "CognitiveSystems-dirty"
        self.detached_wt = self.ws / "CognitiveSystems-detached"
        self.squashed_wt = self.ws / "CognitiveSystems-squashed"

        self.make_branch_worktree("feature-merged", self.merged_wt, merge_into_dev=True)
        self.make_branch_worktree("feature-pending", self.pending_wt, push=True)
        self.make_branch_worktree("feature-squashed", self.squashed_wt, push=True)
        self.make_branch_worktree("feature-dirty", self.dirty_wt, push=False)
        (self.dirty_wt / "dirty.txt").write_text("uncommitted\n")

        # detached worktree at an old local-only commit (no origin ref contains it)
        git(self.cs, "switch", "-c", "feature-old")
        (self.cs / "old.txt").write_text("old work\n")
        git(self.cs, "add", "-A")
        self.commit(self.cs, "old local commit", OLD_DATE)
        old_sha = git(self.cs, "rev-parse", "HEAD").stdout.strip()
        git(self.cs, "switch", "dev")
        git(self.cs, "worktree", "add", "--detach", str(self.detached_wt), old_sha)
        self.old_sha = old_sha

        # orphan dirs and an unregistered worktree remnant
        (self.ws / "scratch-empty").mkdir()
        (self.ws / "scratch-files").mkdir()
        (self.ws / "scratch-files" / "notes.txt").write_text("scratch\n")
        stray = self.cs / ".claude" / "worktrees" / "agent-dead"
        stray.mkdir(parents=True)
        (stray / "leftover.txt").write_text("x\n")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    # ---------- fixture helpers ----------
    def make_clone(self, name: str) -> Path:
        origin = self.base / "origins" / f"{name}.git"
        origin.parent.mkdir(parents=True, exist_ok=True)
        git(self.base, "init", "--bare", "--quiet", "-b", "dev", str(origin))
        dest = self.ws / name
        git(self.base, "clone", "--quiet", str(origin), str(dest))
        git(dest, "config", "user.name", "Test User")
        git(dest, "config", "user.email", "test@example.com")
        (dest / "file.txt").write_text(f"{name}\n")
        git(dest, "add", "-A")
        self.commit(dest, f"{name} init", NOW_DATE)
        git(dest, "push", "--quiet", "-u", "origin", "dev")
        return dest

    def commit(self, repo: Path, message: str, date: str) -> None:
        git(
            repo,
            "commit",
            "--quiet",
            "-m",
            message,
            env={"GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date},
        )

    def make_branch_worktree(
        self, branch: str, path: Path, merge_into_dev: bool = False, push: bool = True
    ) -> None:
        git(self.cs, "switch", "-c", branch)
        (self.cs / f"{branch}.txt").write_text(f"{branch}\n")
        git(self.cs, "add", "-A")
        self.commit(self.cs, branch, NOW_DATE)
        if push:
            git(self.cs, "push", "--quiet", "-u", "origin", branch)
        git(self.cs, "switch", "dev")
        if merge_into_dev:
            git(self.cs, "merge", "--quiet", "--no-ff", "-m", f"merge {branch}", branch)
            git(self.cs, "push", "--quiet", "origin", "dev")
        git(self.cs, "worktree", "add", "--quiet", str(path), branch)

    def env(self) -> dict[str, str]:
        e = os.environ.copy()
        e.update(
            {
                "GIT_CONFIG_NOSYSTEM": "1",
                "HOME": str(self.home),
                "TMPDIR": str(self.base),
                "FAKE_GH_PRS": str(self.prs),
            }
        )
        return e

    def run_script(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            (BASH, str(SCRIPT), "--root", str(self.ws), *args),
            cwd=ROOT,
            text=True,
            capture_output=True,
            env=self.env(),
        )

    def scan(self, extra: tuple[str, ...] = ()):
        return self.run_script(
            "--check", "--format", "tsv", "--no-fetch", "--gh-bin", str(self.gh), *extra
        )

    @staticmethod
    def parse(out: str):
        scan_id = None
        items: dict[str, dict[str, str]] = {}
        for line in out.splitlines():
            if line.startswith("@@CLEANWS\t"):
                for field in line.split("\t"):
                    if field.startswith("scan_id="):
                        scan_id = field.split("=", 1)[1]
            elif line.startswith("@@ITEM\t"):
                rec = line.split("\t")[1:]
                items[rec[0]] = {"state": rec[5], "action": rec[6], "fp": rec[18]}
        return scan_id, items

    def write_decisions(self, scan_id: str, rows: list[tuple[str, str]]) -> Path:
        lines = [
            "# clean-workspace-decisions v1",
            f"# scan_id: {scan_id}",
            "# approved_by: Test User",
            f"# approved_at: {datetime.now(timezone.utc).isoformat()}",
            "# item_id\tdecision\tfingerprint\tnote",
        ]
        for item_id, fp in rows:
            lines.append(f"{item_id}\tremove\t{fp}\t")
        path = self.base / "decisions.tsv"
        path.write_text("\n".join(lines) + "\n")
        return path

    def approve(self, *item_ids: str):
        scan = self.scan()
        scan_id, items = self.parse(scan.stdout)
        self.assertIsNotNone(scan_id)
        rows = []
        for item_id in item_ids:
            self.assertIn(item_id, items, scan.stdout)
            self.assertIn(
                items[item_id]["action"], ("approve", "remove"), (item_id, items[item_id])
            )
            rows.append((item_id, items[item_id]["fp"]))
        decisions = self.write_decisions(scan_id, rows)
        return self.run_script(
            "--apply",
            "--decisions",
            str(decisions),
            "--no-fetch",
            "--gh-bin",
            str(self.gh),
        )

    # ---------- tests ----------
    def test_check_is_read_only(self) -> None:
        before_wts = git(self.cs, "worktree", "list", "--porcelain").stdout
        before_branches = git(self.cs, "for-each-ref", "--format=%(refname)", "refs/heads").stdout
        result = self.scan()
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(before_wts, git(self.cs, "worktree", "list", "--porcelain").stdout)
        self.assertEqual(
            before_branches,
            git(self.cs, "for-each-ref", "--format=%(refname)", "refs/heads").stdout,
        )
        self.assertTrue((self.ws / "scratch-files" / "notes.txt").exists())

    def test_merged_worktree_and_branch_removed(self) -> None:
        result = self.approve(
            "wt:CognitiveSystems:CognitiveSystems-merged",
            "br:CognitiveSystems:feature-merged",
        )
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertFalse(self.merged_wt.exists())
        self.assertEqual("", git(self.cs, "branch", "--list", "feature-merged").stdout.strip())

    def test_pending_worktree_removed_branch_retained(self) -> None:
        result = self.approve("wt:CognitiveSystems:CognitiveSystems-pending")
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertFalse(self.pending_wt.exists())
        self.assertNotEqual("", git(self.cs, "branch", "--list", "feature-pending").stdout.strip())

    def test_dirty_worktree_refused_even_if_approved(self) -> None:
        scan = self.scan()
        scan_id, items = self.parse(scan.stdout)
        item = "wt:CognitiveSystems:CognitiveSystems-dirty"
        self.assertIn(item, items)
        self.assertEqual("keep-dirty", items[item]["state"])
        decisions = self.write_decisions(scan_id, [(item, items[item]["fp"])])
        result = self.run_script(
            "--apply", "--decisions", str(decisions), "--no-fetch", "--gh-bin", str(self.gh)
        )
        self.assertEqual(5, result.returncode, result.stdout + result.stderr)
        self.assertIn("result=refused", result.stdout)
        self.assertTrue((self.dirty_wt / "dirty.txt").exists())

    def test_merged_pr_via_gh_removes_squash_merged_worktree(self) -> None:
        tip = git(self.cs, "rev-parse", "feature-squashed").stdout.strip()
        self.prs.write_text(f"77\tfeature-squashed\tMERGED\tfalse\t2026-12-01T00:00:00Z\t{tip}\n")
        scan = self.scan()
        _, items = self.parse(scan.stdout)
        self.assertEqual("merged", items["wt:CognitiveSystems:CognitiveSystems-squashed"]["state"])
        result = self.approve("wt:CognitiveSystems:CognitiveSystems-squashed")
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertFalse(self.squashed_wt.exists())

    def test_detached_tip_in_merged_pr_is_approved_with_rescue(self) -> None:
        git(self.cs, "switch", "--quiet", "-c", "post-old", self.old_sha)
        (self.cs / "later.txt").write_text("later work\n")
        git(self.cs, "add", "-A")
        self.commit(self.cs, "later work", NOW_DATE)
        later = git(self.cs, "rev-parse", "HEAD").stdout.strip()
        git(self.cs, "switch", "--quiet", "dev")
        self.prs.write_text(
            f"80\tpost-old\tMERGED\tfalse\t2026-12-01T00:00:00Z\t{later}\n"
        )
        scan = self.scan()
        _, items = self.parse(scan.stdout)
        item = "wt:CognitiveSystems:CognitiveSystems-detached"
        self.assertEqual("approve", items[item]["action"], items[item])
        result = self.approve(item)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertFalse(self.detached_wt.exists())
        rescue = git(self.cs, "branch", "--list", "cleanws/rescue/*").stdout.strip()
        self.assertNotEqual("", rescue)
        self.assertIn(self.old_sha, git(self.cs, "rev-parse", rescue.split()[-1]).stdout)

    def test_merged_branch_in_dirty_worktree_is_kept(self) -> None:
        (self.merged_wt / "uncommitted.txt").write_text("x\n")
        scan = self.scan()
        _, items = self.parse(scan.stdout)
        self.assertEqual("keep", items["br:CognitiveSystems:feature-merged"]["action"])
        self.assertEqual("keep", items["wt:CognitiveSystems:CognitiveSystems-merged"]["action"])

    def test_detached_unique_tip_gets_rescue_branch(self) -> None:
        result = self.approve("wt:CognitiveSystems:CognitiveSystems-detached")
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertFalse(self.detached_wt.exists())
        rescue = git(self.cs, "branch", "--list", "cleanws/rescue/*").stdout.strip()
        self.assertNotEqual("", rescue)
        self.assertIn(self.old_sha, git(self.cs, "rev-parse", rescue.split()[-1]).stdout)

    def test_orphan_removed_only_when_listed(self) -> None:
        result = self.approve("od:scratch-files")
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertFalse((self.ws / "scratch-files").exists())
        self.assertTrue((self.ws / "scratch-empty").exists())
        self.assertTrue((self.ws / ".claude").exists())
        self.assertTrue((self.ws / "CLAUDE.md").exists())

    def test_stray_worktree_dir_removed(self) -> None:
        result = self.approve("sw:CognitiveSystems:.claude/worktrees/agent-dead")
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertFalse((self.cs / ".claude" / "worktrees" / "agent-dead").exists())

    def test_decisions_refusals(self) -> None:
        scan = self.scan()
        scan_id, items = self.parse(scan.stdout)
        approved = ("wt:CognitiveSystems:CognitiveSystems-pending", items[
            "wt:CognitiveSystems:CognitiveSystems-pending"
        ]["fp"])

        # bad header
        bad = self.base / "bad.tsv"
        bad.write_text("nope\n")
        self.assertEqual(
            3,
            self.run_script("--apply", "--decisions", str(bad), "--no-fetch").returncode,
        )

        # stale scan
        stale = self.write_decisions("20200101T000000Z-1", [approved])
        self.assertEqual(
            3,
            self.run_script("--apply", "--decisions", str(stale), "--no-fetch").returncode,
        )

        # unknown item (also covers a path traversal attempt)
        outside = self.base / "outside"
        outside.mkdir()
        unknown = self.write_decisions(scan_id, [("od:../outside", "x")])
        result = self.run_script(
            "--apply", "--decisions", str(unknown), "--no-fetch", "--gh-bin", str(self.gh)
        )
        self.assertEqual(3, result.returncode)
        self.assertTrue(outside.exists())

        # fingerprint mismatch (state changed after approval)
        mismatch = self.write_decisions(scan_id, [(approved[0], "bogus")])
        self.assertEqual(
            4,
            self.run_script(
                "--apply", "--decisions", str(mismatch), "--no-fetch", "--gh-bin", str(self.gh)
            ).returncode,
        )

    def test_apply_all_and_verify(self) -> None:
        scan = self.scan()
        scan_id, items = self.parse(scan.stdout)
        rows = [
            (item_id, info["fp"])
            for item_id, info in items.items()
            if info["action"] in ("remove", "approve")
        ]
        self.assertTrue(rows)
        decisions = self.write_decisions(scan_id, rows)
        result = self.run_script(
            "--apply", "--decisions", str(decisions), "--no-fetch", "--gh-bin", str(self.gh)
        )
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)

        # Uncommitted work is never removed, even when the scan is applied.
        self.assertTrue(self.dirty_wt.exists())
        self.assertFalse(self.merged_wt.exists())
        self.assertFalse(self.pending_wt.exists())
        self.assertFalse(self.detached_wt.exists())
        self.assertFalse((self.ws / "scratch-empty").exists())
        self.assertFalse((self.ws / "scratch-files").exists())
        self.assertTrue((self.ws / ".claude").exists())
        self.assertTrue((self.ws / "CLAUDE.md").exists())

        # The human resolves the kept dirty worktree out-of-band (PR, stash, or
        # explicit abandon); once that happens the base reaches its target state.
        subprocess.run(
            ("git", "-C", str(self.ws / "CognitiveSystems"),
             "worktree", "remove", "--force", str(self.dirty_wt)),
            check=True, capture_output=True,
        )

        verify = self.run_script("--verify")
        self.assertEqual(0, verify.returncode, verify.stdout + verify.stderr)
        self.assertIn("clean=yes", verify.stdout)

    def test_cli_contract(self) -> None:
        syntax = subprocess.run((BASH, "-n", str(SCRIPT)), text=True, capture_output=True)
        self.assertEqual(0, syntax.returncode, syntax.stderr)
        help_result = self.run_script("--help")
        self.assertEqual(2, help_result.returncode)
        self.assertIn("Usage:", help_result.stdout)
        scan = self.scan()
        self.assertIn("@@CLEANWS\tv=2", scan.stdout)
        self.assertIn("@@PLAN\t", scan.stdout)


SYNC_SCRIPT = ROOT / "scripts" / "sync-workspace.sh"


@unittest.skipUnless(BASH and GIT, "requires bash and git")
class WorkspaceRootIdentityTests(unittest.TestCase):
    """--apply deletes, so the root check must key on the org's .github clone, never on an
    app repo (a retired repo must not break it) and never on a lookalike remote."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.home = self.base / "home"
        self.home.mkdir()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    # ---------- fixture helpers ----------
    def env(self) -> dict[str, str]:
        e = os.environ.copy()
        e.update({"GIT_CONFIG_NOSYSTEM": "1", "HOME": str(self.home), "TMPDIR": str(self.base)})
        return e

    def make_root(self, name: str, url: str | None = ORG_URL, claude: bool = True,
                  git_clone: bool = True, github_dir: bool = True,
                  empty_git_dir: bool = False) -> Path:
        ws = self.base / name
        ws.mkdir()
        if github_dir:
            gh_dir = ws / ".github"
            gh_dir.mkdir()
            if empty_git_dir:
                (gh_dir / ".git").mkdir()
            elif git_clone:
                git(gh_dir, "init", "--quiet")
                if url is not None:
                    git(gh_dir, "remote", "add", "origin", url)
        if claude:
            (ws / "CLAUDE.md").write_text("# workspace\n")
        return ws

    def root_result(self, ws: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            (BASH, str(SCRIPT), "--root", str(ws), "--check", "--no-fetch", "--no-gh"),
            cwd=ROOT, text=True, capture_output=True, env=env or self.env(), check=False,
        )

    # ---------- clean-workspace.sh ----------
    def test_root_accepts_org_url_forms_without_any_app_repo(self) -> None:
        for i, url in enumerate((
            "https://github.com/automationnexus/.github",
            "https://github.com/AutomationNexus/.github.git",
            "git@github.com:AutomationNexus/.github.git",
            "ssh://git@github.com/automationnexus/.github",
            "https://x-access-token:tok@github.com/AutomationNexus/.github.git",
        )):
            with self.subTest(url=url):
                res = self.root_result(self.make_root(f"ok{i}", url))
                self.assertEqual(0, res.returncode, res.stdout + res.stderr)

    def test_root_refused_when_identity_missing(self) -> None:
        cases = {
            "no-github-dir": ({"github_dir": False}, "(missing .github/)"),
            "not-a-clone": ({"git_clone": False}, "(.github/ is not a git clone)"),
            "empty-git-dir": ({"empty_git_dir": True}, "could not read the origin remote"),
            "no-remote": ({"url": None}, "could not read the origin remote"),
            "wrong-repo": ({"url": "https://github.com/AutomationNexus/Uploadarr.git"}, "origin is not"),
            "wrong-org": ({"url": "https://github.com/someoneelse/.github.git"}, "origin is not"),
            "lookalike": ({"url": "https://github.com/AutomationNexus/.github-evil.git"}, "origin is not"),
            "other-host-path": ({"url": "https://evil.example/x@github.com/AutomationNexus/.github"}, "origin is not"),
            "other-host-slash": ({"url": "https://evil.example/@github.com/automationnexus/.github.git"}, "origin is not"),
            "other-host-nested": ({"url": "https://gitlab.com/a/b@github.com/AutomationNexus/.github"}, "origin is not"),
            "github-as-userinfo": ({"url": "https://github.com@evil.example/AutomationNexus/.github.git"}, "origin is not"),
            "no-claude-md": ({"claude": False}, "(missing CLAUDE.md)"),
        }
        for name, (kwargs, reason) in cases.items():
            with self.subTest(case=name):
                res = self.root_result(self.make_root(name, **kwargs))
                self.assertEqual(2, res.returncode, res.stdout + res.stderr)
                self.assertIn("does not look like", res.stderr)
                self.assertIn(reason, res.stderr)

    def test_root_check_ignores_inherited_git_dir(self) -> None:
        # A leaked GIT_DIR pointing at a genuine org clone must not vouch for a root whose
        # own .github/ is something else.
        genuine = self.make_root("genuine")
        impostor = self.make_root("impostor", url="https://github.com/someoneelse/.github.git")
        env = self.env()
        env["GIT_DIR"] = str(genuine / ".github" / ".git")
        res = self.root_result(impostor, env=env)
        self.assertEqual(2, res.returncode, res.stdout + res.stderr)
        self.assertIn("origin is not", res.stderr)

    # ---------- sync-workspace.sh ----------
    def sync_check(self, ws: Path) -> subprocess.CompletedProcess[str]:
        repo = ws / ".github-wt"
        (repo / "scripts").mkdir(parents=True)
        shutil.copy(SYNC_SCRIPT, repo / "scripts" / "sync-workspace.sh")
        (repo / "workspace").mkdir()
        (repo / "workspace" / "CLAUDE.md").write_text("# workspace\n")
        return subprocess.run(
            (BASH, str(repo / "scripts" / "sync-workspace.sh"), "--check"),
            cwd=repo, text=True, capture_output=True, env=self.env(), check=False,
        )

    def test_sync_workspace_keys_on_the_github_clone(self) -> None:
        ok = self.sync_check(self.make_root("sync-ok", claude=False))
        self.assertNotIn("does not look like", ok.stderr)
        for name, url in (
            ("sync-wrong-org", "https://github.com/someoneelse/.github.git"),
            ("sync-other-host", "https://evil.example/x@github.com/AutomationNexus/.github"),
        ):
            with self.subTest(case=name):
                res = self.sync_check(self.make_root(name, url=url, claude=False))
                self.assertEqual(1, res.returncode, res.stdout + res.stderr)
                self.assertIn("does not look like", res.stderr)


if __name__ == "__main__":
    unittest.main()
