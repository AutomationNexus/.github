"""Ways in which scripts/clean-workspace.sh could still lose work, each one closed by a guard.

The fixtures are the throwaway roots of test_clean_workspace_guards.
"""

from __future__ import annotations

import subprocess
import unittest
from pathlib import Path

import test_clean_workspace_guards as guards
import test_domain_layout as layout


class WorkCase(guards.GuardCase):
    def detached_worktree(self, wt: Path) -> Path:
        """A worktree on no branch, at origin/dev, last used long ago."""
        layout.git(self.repo, "worktree", "add", "--quiet", "--detach", str(wt), "origin/dev",
                   env={"GIT_COMMITTER_DATE": layout.NOW_DATE})
        return wt

    def commit_in(self, wt: Path, name: str) -> str:
        layout.write(wt / name)
        layout.git(wt, "add", "-A")
        self.factory.commit(wt, name)
        return layout.git(wt, "rev-parse", "HEAD").stdout.strip()

    def rows(self, scan: subprocess.CompletedProcess[str]) -> list[list[str]]:
        self.assertEqual(0, scan.returncode, scan.stdout + scan.stderr)
        return [line.split("\t")[1:] for line in scan.stdout.splitlines() if line.startswith("@@ITEM\t")]

    def apply_rows(self, scan: subprocess.CompletedProcess[str],
                   *rows: tuple[str, str, str]) -> subprocess.CompletedProcess[str]:
        """--apply with (id, decision, fingerprint) rows, keep rows included."""
        path = self.base / "decisions.tsv"
        path.write_text(
            f"# clean-workspace-decisions v1\n# scan_id: {layout.parse_scan_id(scan.stdout)}\n"
            "# approved_by: Test User\n# approved_at: 2026-12-25T00:00:00Z\n"
            + "".join("\t".join(row) + "\tnote\n" for row in rows), encoding="utf-8", newline="\n")
        return self.bash(guards.CLEAN_SCRIPT, "--root", str(self.ws), "--apply", "--decisions",
                         str(path), "--no-fetch", "--no-gh")


@unittest.skipUnless(layout.BASH and layout.GIT, "requires bash and git")
class ItemIdTests(WorkCase):
    """An approval names an item by its id, so an id must never mean two things."""

    def test_two_worktrees_with_the_same_folder_name_are_told_apart(self) -> None:
        kept = self.detached_worktree(self.ws / "_worktrees" / "same")
        gone = self.detached_worktree(self.repo / ".claude" / "worktrees" / "same")
        plain = self.detached_worktree(self.ws / "_worktrees" / "plain")
        layout.add_exclude(self.repo, "notes.local")
        layout.write(kept / "notes.local")
        scan = self.scan()
        rows = {("kept" if "/_worktrees/" in r[4] else "gone"): r for r in self.rows(scan)
                if r[1] == "worktree" and r[4].endswith("/same")}
        self.assertIn("wt:Uploadarr:plain", [r[0] for r in self.rows(scan)])   # no twin: the short id
        res = self.apply_rows(scan, (rows["kept"][0], "keep", rows["kept"][18]),
                              (rows["gone"][0], "remove", rows["gone"][18]))
        self.assertTrue((kept / "notes.local").is_file(), res.stdout + res.stderr)
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertFalse(gone.exists())
        self.assertTrue(plain.exists())

    def test_an_id_with_a_keep_row_and_a_remove_row_is_refused(self) -> None:
        folder = layout.write(self.ws / "design-mocks" / "notes.txt").parent
        scan = self.scan()
        fp = layout.parse_items(scan.stdout)["od:design-mocks"]["fp"]
        res = self.apply_rows(scan, ("od:design-mocks", "remove", fp), ("od:design-mocks", "keep", fp))
        self.assertEqual(3, res.returncode, res.stdout + res.stderr)
        self.assertIn("duplicate item", res.stderr)
        self.assertTrue(folder.is_dir())

    def test_an_id_that_the_scan_gives_twice_is_refused(self) -> None:
        # a tab in a folder name ends the id early
        folder = layout.write(self.ws / "mocks" / "notes.txt").parent
        subprocess.run((layout.BASH or "bash", "-c", "mkdir $'mocks\\tnew'"), cwd=self.ws, check=True)
        scan = self.scan()
        row = next(r for r in self.rows(scan) if r[0] == "od:mocks")
        res = self.apply_rows(scan, ("od:mocks", "remove", row[18]))
        self.assertEqual(3, res.returncode, res.stdout + res.stderr)
        self.assertIn("more than one item", res.stderr)
        self.assertTrue(folder.is_dir())


@unittest.skipUnless(layout.BASH and layout.GIT, "requires bash and git")
class MovedWorktreeTests(WorkCase):
    """The git data of a worktree that was moved by hand is all that points at its commits."""

    def test_removing_another_item_leaves_its_git_data(self) -> None:
        wt = self.detached_worktree(self.ws / "_worktrees" / "det")
        tip = self.commit_in(wt, "unique.txt")
        moved = wt.rename(wt.with_name("det-moved"))
        for mode in ("prune", "apply"):
            with self.subTest(mode=mode):
                other = self.merged_worktree(mode)
                res = self.prune() if mode == "prune" else self.apply(f"wt:Uploadarr:Uploadarr-{mode}")
                self.assertEqual(0, res.returncode, res.stdout + res.stderr)
                self.assertFalse(other.exists())
                self.assertTrue((self.repo / ".git" / "worktrees" / "det" / "HEAD").is_file())
                self.assertEqual(tip, layout.git(moved, "rev-parse", "HEAD").stdout.strip())


if __name__ == "__main__":
    unittest.main()
