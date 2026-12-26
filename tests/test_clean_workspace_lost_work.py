"""Ways in which scripts/clean-workspace.sh could still lose work, each one closed by a guard.

The fixtures are the throwaway roots of test_clean_workspace_guards.
"""

from __future__ import annotations

import os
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

    def run_late(self, tool: str, when: str, late: str, *args: str,
                 always: bool = False) -> subprocess.CompletedProcess[str]:
        """Run the script with a TOOL in front of the real one that runs LATE once: after the scan
        has ended, at the first call whose arguments match the shell pattern WHEN. With ALWAYS it
        runs at every such call, during the scan too."""
        after_scan = '[ ! -e "$AN_FIRED" ] && grep -q "@@PLAN" "$AN_REPORT" 2>/dev/null'
        shim_dir, report, fired = self.base / "shim", self.base / "report.txt", self.base / "fired"
        real = Path(layout.GIT or "git").as_posix() if tool == "git" else f"/usr/bin/{tool}"
        for old in (report, fired, shim_dir / "git", shim_dir / "find", shim_dir / "awk"):
            old.unlink(missing_ok=True)
        layout.write(
            shim_dir / tool,
            "#!/bin/sh\n"
            f'case "$*" in {when})\n'
            f"  if {':' if always else after_scan}; then\n"
            '    : > "$AN_FIRED"\n'
            f"    {late}\n"
            "  fi ;;\n"
            "esac\n"
            f'exec "{real}" "$@"\n',
        ).chmod(0o755)
        env = self.env()
        path_key = next(k for k in env if k.upper() == "PATH")
        env[path_key] = str(shim_dir) + os.pathsep + env[path_key]
        env.update({"AN_FIRED": fired.as_posix(), "AN_REPORT": report.as_posix()})
        res = layout.run_bash(env, guards.CLEAN_SCRIPT, "--root", str(self.ws), *args, "--no-fetch",
                              "--no-gh", "--report", str(report))
        self.assertTrue(fired.exists(), "the late change never happened: " + res.stdout + res.stderr)
        return res

    def approval(self, *item_ids: str) -> tuple[str, ...]:
        """The arguments of --apply for these items, as a fresh scan sees them."""
        scan = self.scan()
        items = layout.parse_items(scan.stdout)
        rows = [(item_id, items[item_id]["fp"]) for item_id in item_ids]
        return ("--apply", "--decisions", str(self.write_decisions(layout.parse_scan_id(scan.stdout), rows)))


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


@unittest.skipUnless(layout.BASH and layout.GIT, "requires bash and git")
class LateCommitTests(WorkCase):
    """A session can commit while the script is still looking for links or waits for its second try."""

    def late_commit(self, wt: Path, date: str = "") -> str:
        dates = f'export GIT_AUTHOR_DATE="{date}" GIT_COMMITTER_DATE="{date}"; ' if date else ""
        return (f'( cd "{wt.as_posix()}" && {dates}echo late > late.txt && git add late.txt'
                " && git commit -qm late ) >/dev/null 2>&1")

    def check_late_commit(self, date: str, reason: str) -> None:
        by_apply = self.detached_worktree(self.ws / "_worktrees" / "late-apply")
        by_prune = self.detached_worktree(self.ws / "_worktrees" / "late-prune")
        for wt, args in ((by_apply, self.approval("wt:Uploadarr:late-apply")), (by_prune, ("--prune",))):
            with self.subTest(mode=args[0]):
                res = self.run_late("find", f'*"{wt.name}"*"-type l"*', self.late_commit(wt, date), *args)
                self.assertTrue((wt / "late.txt").is_file(), res.stdout + res.stderr)
                self.assertEqual(5, res.returncode, res.stdout + res.stderr)
                self.assertIn(reason, res.stdout)

    def test_a_commit_made_during_the_search_for_links_is_noticed(self) -> None:
        self.check_late_commit("", "may be in use")

    def test_a_detached_worktree_at_another_commit_is_kept(self) -> None:
        # an old date, so that only the commit itself gives it away
        self.check_late_commit(layout.NOW_DATE, "no longer the commit of the scan")

    def test_a_commit_made_before_the_second_try_is_noticed(self) -> None:
        wt = self.detached_worktree(self.ws / "_worktrees" / "late")
        args = self.approval("wt:Uploadarr:late")
        res = self.run_late("git", '*"worktree remove"*', self.late_commit(wt) + "; exit 1", *args)
        self.assertTrue((wt / "late.txt").is_file(), res.stdout + res.stderr)
        self.assertEqual(5, res.returncode, res.stdout + res.stderr)

    def test_a_branch_that_moved_after_the_scan_is_kept(self) -> None:
        dev = layout.git(self.repo, "rev-parse", "origin/dev").stdout.strip()
        new = layout.git(self.repo, "commit-tree", f"{dev}^{{tree}}", "-p", dev, "-m", "late").stdout.strip()
        for name in ("moved-apply", "moved-prune"):
            layout.git(self.repo, "branch", name, dev)
        late = f'"{Path(layout.GIT or "git").as_posix()}" -C "{self.repo.as_posix()}" update-ref refs/heads/%s {new}'
        for name, args in (("moved-apply", self.approval("br:Uploadarr:moved-apply")), ("moved-prune", ("--prune",))):
            with self.subTest(mode=args[0]):
                res = self.run_late("git", '*"worktree list"*|*"branch -D"*', late % name, *args)
                self.assertTrue(self.has_branch(name), res.stdout + res.stderr)
                self.assertEqual(new, layout.git(self.repo, "rev-parse", name).stdout.strip())
                self.assertEqual(5, res.returncode, res.stdout + res.stderr)
                self.assertIn("no longer points at the commit of the scan", res.stdout)

    def test_a_branch_that_a_rebase_needs_is_kept(self) -> None:
        # `git branch -D` refused this by itself; comparing and deleting in one step does not
        layout.git(self.repo, "branch", "rebasing", "origin/dev")
        wt = self.detached_worktree(self.ws / "_worktrees" / "rebase")
        layout.write(self.git_dir(wt) / "rebase-merge" / "head-name", "refs/heads/rebasing\n")
        res = self.apply("br:Uploadarr:rebasing")
        self.assertEqual(5, res.returncode, res.stdout + res.stderr)
        self.assertTrue(self.has_branch("rebasing"))


@unittest.skipUnless(layout.BASH and layout.GIT, "requires bash and git")
class KeptByTheScanTests(WorkCase):
    def test_an_approval_does_not_delete_a_branch_the_scan_keeps(self) -> None:
        layout.git(self.repo, "switch", "--quiet", "-c", "lonely")
        self.commit_in(self.repo, "lonely.txt")
        layout.git(self.repo, "switch", "--quiet", "dev")
        self.assertEqual("keep", self.items()["br:Uploadarr:lonely"]["action"])
        res = self.apply("br:Uploadarr:lonely")
        self.assertTrue(self.has_branch("lonely"), res.stdout + res.stderr)
        self.assertEqual(5, res.returncode, res.stdout + res.stderr)
        self.assertIn("the scan keeps it", res.stdout)


@unittest.skipUnless(layout.BASH and layout.GIT, "requires bash and git")
class HiddenEditTests(WorkCase):
    """Two flags of the git index hide a change from `git status`."""

    def test_an_edit_that_git_status_does_not_show_keeps_the_worktree(self) -> None:
        for name, flag in (("skipped", "--skip-worktree"), ("assumed", "--assume-unchanged"),
                           ("missing", "--skip-worktree"), ("same", "--skip-worktree")):
            wt = self.merged_worktree(name)
            layout.git(wt, "update-index", flag, "file.txt")
            if name == "missing":
                (wt / "file.txt").unlink()
            elif name != "same":
                layout.write(wt / "file.txt", "my local work\n")
        items = self.items()
        for name in ("skipped", "assumed", "missing"):
            self.assert_kept(items, name, "keep-dirty")
        self.assertIn("skip-worktree", items["wt:Uploadarr:Uploadarr-skipped"]["note"])
        self.assertEqual("remove", items["wt:Uploadarr:Uploadarr-same"]["action"])   # nothing is lost

        res = self.prune()
        for name in ("skipped", "assumed"):
            self.assertEqual("my local work\n", (self.ws / "_worktrees" / f"Uploadarr-{name}" / "file.txt").read_text(),
                             res.stdout + res.stderr)


@unittest.skipUnless(layout.BASH and layout.GIT, "requires bash and git")
class MoreSecretNamesTests(WorkCase):
    NAMES = ("secrets/token.txt", "credentials.json", "deploy/.git-credentials", "prod.env", ".npmrc", "CLAUDE.local.md")

    def setUp(self) -> None:
        super().setUp()
        layout.add_exclude(self.repo, "secrets/", "*credentials*", "*.env", ".npmrc", "CLAUDE.local.md", "lib/")

    def test_each_of_them_is_named_and_stops_prune(self) -> None:
        wt, plain = self.merged_worktree("noted"), self.merged_worktree("plain")
        for name in self.NAMES:
            layout.write(wt / name)
        layout.write(plain / "lib" / "credentials.py")   # code of an installed package
        named = next(r[20] for r in self.rows(self.scan()) if r[0] == "wt:Uploadarr:Uploadarr-noted")
        self.assertEqual(set(self.NAMES), set(named.split(", ")))
        res = self.prune()
        self.assertEqual(5, res.returncode, res.stdout + res.stderr)
        kept = next(line for line in res.stdout.splitlines() if "KEPT worktree Uploadarr-noted" in line)
        for name in self.NAMES:
            self.assertTrue((wt / name).is_file())
            self.assertIn(name, kept)
        self.assertFalse(plain.exists(), res.stdout)

    def test_one_that_appears_after_the_scan_is_not_covered_by_the_approval(self) -> None:
        wt = self.merged_worktree("late")
        late = f'echo x > "{(wt / "prod.env").as_posix()}"'
        res = self.run_late("find", '*"Uploadarr-late"*"-type l"*', late, *self.approval("wt:Uploadarr:Uploadarr-late"))
        self.assertTrue((wt / "prod.env").is_file(), res.stdout + res.stderr)
        self.assertEqual(5, res.returncode, res.stdout + res.stderr)
        self.assertIn("nobody has approved: prod.env", res.stdout)


@unittest.skipUnless(layout.BASH and layout.GIT, "requires bash and git")
class LeftoverFolderChangeTests(WorkCase):
    """A small edit deep inside changes neither the size in KB nor the date of the folder itself."""

    def test_an_edit_deep_inside_makes_the_approval_void(self) -> None:
        for item, folder in (("od:old-scratch", self.ws / "old-scratch"),
                             ("sw:Uploadarr:.claude/worktrees/gone", self.repo / ".claude" / "worktrees" / "gone")):
            with self.subTest(item=item):
                notes = layout.write(folder / "a" / "b" / "notes.txt", "one line\n")
                scan = self.scan()
                layout.write(notes, "two line\n")
                res = self.apply(item, scan=scan)
                self.assertTrue(notes.is_file(), res.stdout + res.stderr)
                self.assertEqual(4, res.returncode, res.stdout + res.stderr)

    def test_an_edit_after_the_second_scan_is_noticed_too(self) -> None:
        notes = layout.write(self.ws / "old-scratch" / "a" / "b" / "notes.txt", "one line\n")
        late = f'echo "two line" > "{notes.as_posix()}"'
        res = self.run_late("find", '*"old-scratch"*"-name .git"*', late, *self.approval("od:old-scratch"))
        self.assertTrue(notes.is_file(), res.stdout + res.stderr)
        self.assertEqual(5, res.returncode, res.stdout + res.stderr)
        self.assertIn("changed after the scan", res.stdout)


@unittest.skipUnless(layout.BASH and layout.GIT, "requires bash and git")
class OnlyALinkTests(WorkCase):
    def test_a_folder_that_holds_only_a_link_is_not_called_empty(self) -> None:
        target = layout.write(self.ws / "apps" / "shared-packages" / "keep.txt").parent
        orphan, remnant = self.ws / "old-scratch", self.repo / ".claude" / "worktrees" / "gone"
        for folder in (orphan, remnant):
            (folder / "sub").mkdir(parents=True)
            self.link(folder / "sub" / "packages", target)
        (self.ws / "really-empty").mkdir()
        items = self.items()
        for item in ("od:old-scratch", "sw:Uploadarr:.claude/worktrees/gone"):
            self.assertEqual(("protected", "keep"), (items[item]["state"], items[item]["action"]), items[item])
            self.assertIn("only a link", items[item]["note"])
            self.assertEqual(3, self.apply(item).returncode)
        self.assertEqual(("approve", "empty directory remnant"),
                         (items["od:really-empty"]["action"], items["od:really-empty"]["note"]))

    def test_the_command_file_explains_every_exit_code_of_apply(self) -> None:
        text = guards.COMMAND_FILE.read_text(encoding="utf-8")
        for code in (3, 4, 5):
            self.assertIn(f"Exit {code} means", " ".join(text.split()))


@unittest.skipUnless(layout.BASH and layout.GIT, "requires bash and git")
class FailedCheckTests(WorkCase):
    """A check that fails has found out nothing. It must never read as "nothing to lose"."""

    def test_prune_keeps_a_worktree_that_it_could_not_check(self) -> None:
        layout.add_exclude(self.repo, "nested/")
        hidden, nested = self.merged_worktree("hidden"), self.merged_worktree("nested")
        layout.git(hidden, "update-index", "--skip-worktree", "file.txt")
        layout.write(hidden / "file.txt", "my local work\n")
        layout.git(self.base, "init", "--quiet", str(nested / "nested" / "clone"))
        for tool, when, reason in (
            ("git", '*"ls-files -v"*', "could not check for hidden edits"),
            ("git", '*"status --porcelain"*', "could not check for uncommitted changes"),
            ("find", '*"-name .git"*', "could not check for git checkouts inside it"),
            ("git", '*"worktree list"*', "git cannot list the worktrees"),
        ):
            with self.subTest(failing=when):
                res = self.run_late(tool, when, "exit 128", "--prune", always=True)
                self.assertTrue(hidden.is_dir() and nested.is_dir(), res.stdout + res.stderr)
                self.assertEqual("my local work\n", (hidden / "file.txt").read_text())
                self.assertEqual(0, res.returncode, res.stdout + res.stderr)
                self.assertIn(reason, res.stdout)

    def test_a_check_that_fails_only_after_the_scan_keeps_it_too(self) -> None:
        wt = self.merged_worktree("late")
        res = self.run_late("git", '*"Uploadarr-late "*"ls-files -v"*', "exit 128", "--prune")
        self.assertTrue(wt.is_dir(), res.stdout + res.stderr)
        self.assertEqual(5, res.returncode, res.stdout + res.stderr)
        self.assertIn("KEPT worktree Uploadarr-late [late]: could not check for hidden edits", res.stdout)

    def test_a_folder_that_cannot_be_compared_is_not_removed(self) -> None:
        notes = layout.write(self.ws / "old-scratch" / "a" / "notes.txt", "one line\n")
        with self.subTest(failing="awk, after the scan"):
            res = self.run_late("awk", "*newest*", "exit 2", *self.approval("od:old-scratch"))
            self.assertTrue(notes.is_file(), res.stdout + res.stderr)
            self.assertEqual(5, res.returncode, res.stdout + res.stderr)
            self.assertIn("could not check whether something in it changed", res.stdout)
        layout.write(notes, "one line\n")
        with self.subTest(failing="find, in both scans"):
            failing = ("find", '*"%T@"*', "exit 1")
            scan = self.run_late(*failing, "--check", always=True)
            fp = layout.parse_items(scan.stdout)["od:old-scratch"]["fp"]
            layout.write(notes, "two line\n")
            decisions = self.write_decisions(layout.parse_scan_id(scan.stdout), [("od:old-scratch", fp)])
            res = self.run_late(*failing, "--apply", "--decisions", str(decisions), always=True)
            self.assertTrue(notes.is_file(), res.stdout + res.stderr)
            self.assertEqual(4, res.returncode, res.stdout + res.stderr)

    def test_a_sparse_worktree_is_kept_for_the_true_reason(self) -> None:
        wt = self.merged_worktree("sparse")
        layout.git(wt, "sparse-checkout", "set", "--no-cone", "/*", "!/file.txt")
        self.assertFalse((wt / "file.txt").exists())
        items = self.items()
        self.assert_kept(items, "sparse", "keep-dirty")
        for item in ("wt:Uploadarr:Uploadarr-sparse", "br:Uploadarr:sparse"):
            self.assertIn("sparse checkout", items[item]["note"])
            self.assertNotIn("uncommitted", items[item]["note"])

    def test_prune_reports_a_checkout_that_it_could_not_switch(self) -> None:
        layout.git(self.repo, "switch", "--quiet", "-c", "parked", "origin/dev")
        layout.git(self.repo, "worktree", "add", "--quiet", str(self.ws / "_worktrees" / "on-dev"), "dev")
        res = self.prune()   # git refuses: dev is checked out in the worktree
        self.assertEqual("parked", layout.git(self.repo, "branch", "--show-current").stdout.strip())
        self.assertIn("FAILED to re-point checkout [parked]", res.stdout)
        self.assertNotIn("re-pointed checkout", res.stdout)
        self.assertEqual(5, res.returncode, res.stdout + res.stderr)

    def test_a_dry_run_with_prune_is_refused_and_removes_nothing(self) -> None:
        done = self.merged_worktree("done")
        res = self.bash(layout.CLEAN_SCRIPT, "--root", str(self.ws), "--prune", "--dry-run", "--no-fetch", "--no-gh")
        self.assertTrue(done.is_dir(), res.stdout + res.stderr)
        self.assertEqual(2, res.returncode, res.stdout + res.stderr)
        self.assertIn("--dry-run works only with --apply", res.stderr)

    def test_a_check_that_dies_without_an_answer_keeps_the_worktree(self) -> None:
        wt = self.merged_worktree("silent")
        whole = layout.CLEAN_SCRIPT.read_text(encoding="utf-8")
        for name, code, reason in (
            ("nested_work_below", 1, ""),   # the whole run stops
            ("ignored_info", 5, "KEPT worktree Uploadarr-silent [silent]: its ignored files could not be checked"),
        ):
            with self.subTest(dies=name):
                self.assertEqual(1, whole.count(f"\n{name}() {{"))
                broken = self.base / f"dies-in-{name}.sh"
                broken.write_text(
                    whole.replace(f"\n{name}() {{", f"\n{name}() {{ exit 1;"), encoding="utf-8", newline="\n"
                )
                res = self.bash(broken, "--root", str(self.ws), "--no-fetch", "--no-gh", "--prune")
                self.assertTrue(wt.is_dir(), res.stdout + res.stderr)
                self.assertEqual(code, res.returncode, res.stdout + res.stderr)
                self.assertIn(reason, res.stdout)


if __name__ == "__main__":
    unittest.main()
