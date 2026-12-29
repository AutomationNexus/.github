"""Guards of scripts/clean-workspace.sh that keep a worktree another session still needs.

Every fixture is a throwaway root in a temp folder with real git repositories. A worktree made by
RepoFactory has an old entry in its logs/HEAD, so without a guard each one here is removable; each
class keeps such a plain worktree next to the guarded ones as the control.
"""

from __future__ import annotations

import os
import re
import subprocess
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

import test_domain_layout as layout

CLEAN_SCRIPT = layout.CLEAN_SCRIPT
COMMAND_FILE = layout.ROOT / "workspace/domains/platform/.claude/commands/clean-workspace.md"


class GuardCase(layout.DomainRootLinkCase):
    def merged_worktree(self, name: str) -> Path:
        wt = self.ws / "_worktrees" / f"Uploadarr-{name}"
        self.factory.branch_worktree(self.repo, name, wt, merge_into_dev=True)
        return wt

    def git_dir(self, wt: Path) -> Path:
        return Path(layout.git(wt, "rev-parse", "--absolute-git-dir").stdout.strip())

    def items(self) -> dict[str, dict[str, str]]:
        scan = self.scan()
        self.assertEqual(0, scan.returncode, scan.stdout + scan.stderr)
        return layout.parse_items(scan.stdout)

    def has_branch(self, name: str) -> bool:
        return bool(layout.git(self.repo, "branch", "--list", name).stdout.strip())

    def assert_kept(self, items: dict[str, dict[str, str]], name: str, state: str) -> None:
        """The worktree and the branch checked out in it are both off the removal list."""
        for item_id in (f"wt:Uploadarr:Uploadarr-{name}", f"br:Uploadarr:{name}"):
            self.assertEqual((state, "keep"), (items[item_id]["state"], items[item_id]["action"]),
                             items[item_id])


@unittest.skipUnless(layout.BASH and layout.GIT, "requires bash and git")
class WorktreeInUseTests(GuardCase):
    def test_a_lock_file_keeps_the_worktree(self) -> None:
        wt, plain = self.merged_worktree("busy"), self.merged_worktree("plain")
        (self.git_dir(wt) / "index.lock").write_text("")
        items = self.items()
        self.assert_kept(items, "busy", "active")
        self.assertIn("index.lock", items["wt:Uploadarr:Uploadarr-busy"]["note"])
        self.assertEqual("remove", items["wt:Uploadarr:Uploadarr-plain"]["action"])

        res = self.prune()
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertTrue((wt / "file.txt").is_file(), res.stdout)
        self.assertTrue(self.has_branch("busy"))
        self.assertFalse(plain.exists(), res.stdout)

    def test_an_approval_does_not_beat_a_lock_file(self) -> None:
        wt = self.merged_worktree("busy")
        (self.git_dir(wt) / "index.lock").write_text("")
        res = self.apply("wt:Uploadarr:Uploadarr-busy")
        self.assertEqual(5, res.returncode, res.stdout + res.stderr)
        self.assertIn("result=refused", res.stdout)
        self.assertTrue((wt / "file.txt").is_file())

    def test_a_new_worktree_without_commits_is_kept(self) -> None:
        wt = self.ws / "_worktrees" / "Uploadarr-fresh"
        layout.git(self.repo, "worktree", "add", "--quiet", "-b", "fresh", str(wt), "origin/dev")
        self.assert_kept(self.items(), "fresh", "active")
        res = self.prune()
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertTrue((wt / "file.txt").is_file(), res.stdout)
        self.assertTrue(self.has_branch("fresh"))

    def test_an_old_last_line_does_not_hide_a_young_entry(self) -> None:
        wt = self.merged_worktree("mixed")
        log = self.git_dir(wt) / "logs" / "HEAD"
        old_line = log.read_text().splitlines()[-1]
        young = re.sub(r"> \d+ ", f"> {int(time.time()) - 3600} ", old_line)
        log.write_text(f"{young}\n{old_line}\n", newline="\n")
        self.assert_kept(self.items(), "mixed", "active")

    def test_what_cannot_be_read_counts_as_in_use(self) -> None:
        no_log, garbled, no_git = (self.merged_worktree(n) for n in ("nolog", "garbled", "nogit"))
        (self.git_dir(no_log) / "logs" / "HEAD").unlink()
        (self.git_dir(garbled) / "logs" / "HEAD").write_text("not a log line\n")
        (no_git / ".git").unlink()
        items = self.items()
        for name in ("nolog", "garbled", "nogit"):
            self.assert_kept(items, name, "active")

    def test_an_emptied_log_is_judged_by_its_own_date(self) -> None:
        # git empties the log of a worktree whose entries have all expired
        old, young = self.merged_worktree("oldlog"), self.merged_worktree("younglog")
        for wt in (old, young):
            (self.git_dir(wt) / "logs" / "HEAD").write_text("")
        two_days_ago = time.time() - 2 * 86400
        os.utime(self.git_dir(old) / "logs" / "HEAD", (two_days_ago, two_days_ago))
        items = self.items()
        self.assertEqual("remove", items["wt:Uploadarr:Uploadarr-oldlog"]["action"])
        self.assert_kept(items, "younglog", "active")


@unittest.skipUnless(layout.BASH and layout.GIT, "requires bash and git")
class LateChangeTests(GuardCase):
    """The scan is minutes old when a worktree is removed. A `git` shim runs LATE once, at the
    first look at the worktree after the scan has ended."""

    def run_with_late_change(self, late: str, *args: str) -> subprocess.CompletedProcess[str]:
        shim_dir, report = self.base / "shim", self.base / "report.txt"
        shim = layout.write(
            shim_dir / "git",
            "#!/bin/sh\n"
            'case "$*" in\n'
            '  *"Uploadarr-late status --porcelain"*)\n'
            '    if [ ! -e "$AN_FIRED" ] && grep -q "@@PLAN" "$AN_REPORT" 2>/dev/null; then\n'
            '      : > "$AN_FIRED"\n'
            f"      {late}\n"
            "    fi ;;\n"
            "esac\n"
            'exec "$AN_REAL_GIT" "$@"\n',
        )
        shim.chmod(0o755)
        fired = self.base / "fired"
        fired.unlink(missing_ok=True)
        env = self.env()
        path_key = next(k for k in env if k.upper() == "PATH")
        env[path_key] = str(shim_dir) + os.pathsep + env[path_key]
        env.update({"AN_FIRED": fired.as_posix(), "AN_REPORT": report.as_posix(),
                    "AN_REAL_GIT": Path(layout.GIT or "git").as_posix()})
        res = layout.run_bash(env, CLEAN_SCRIPT, "--root", str(self.ws), *args, "--no-fetch",
                              "--no-gh", "--report", str(report))
        self.assertTrue(fired.exists(), "the late change never happened: " + res.stdout + res.stderr)
        return res

    def check_both_ways(self, late: str, reason: str) -> None:
        """--prune and --apply both refuse because of what LATE did."""
        wt = self.ws / "_worktrees" / "Uploadarr-late"
        scan = self.scan()
        item = "wt:Uploadarr:Uploadarr-late"
        rec = layout.parse_items(scan.stdout)[item]
        self.assertEqual("remove", rec["action"], rec)
        decisions = self.write_decisions(layout.parse_scan_id(scan.stdout), [(item, rec["fp"])])
        for args in (("--prune",), ("--apply", "--decisions", str(decisions))):
            with self.subTest(mode=args[0]):
                res = self.run_with_late_change(late, *args)
                self.assertEqual(5, res.returncode, res.stdout + res.stderr)
                self.assertIn(reason, res.stdout)
                self.assertTrue((wt / "file.txt").is_file())
                self.undo_late_change()

    def undo_late_change(self) -> None:
        self.late_path.unlink(missing_ok=True)

    def test_a_session_that_starts_after_the_scan_keeps_its_worktree(self) -> None:
        self.late_path = self.git_dir(self.merged_worktree("late")) / "index.lock"
        self.check_both_ways(f': > "{self.late_path.as_posix()}"', "may be in use")

    def test_a_link_that_appears_after_the_scan_keeps_the_worktree(self) -> None:
        self.late_path = self.merged_worktree("late") / "vendor" / "shared"
        self.late_path.parent.mkdir()
        target = layout.write(self.ws / "apps" / "shared-packages" / "keep.txt").parent
        if os.name == "nt":
            late = (f'MSYS2_ARG_CONV_EXCL="*" cmd /c mklink /J "$(cygpath -w "{self.late_path.as_posix()}")"'
                    f' "$(cygpath -w "{target.as_posix()}")" >/dev/null')
        else:
            late = f'ln -s "{target.as_posix()}" "{self.late_path.as_posix()}"'
        self._links.append(self.late_path)
        self.undo_late_change = lambda: layout.remove_dir_link(self.late_path)  # type: ignore[method-assign]
        self.check_both_ways(late, "holds a link to a folder: vendor/shared")
        self.assertTrue((target / "keep.txt").is_file())


@unittest.skipUnless(layout.BASH and layout.GIT, "requires bash and git")
class LinkInsideWorktreeTests(GuardCase):
    """`git worktree remove` of some Git for Windows versions goes through a junction and deletes
    what is in the folder behind it (a node_modules shared with a living clone)."""

    def setUp(self) -> None:
        super().setUp()
        self.wt, self.plain = self.merged_worktree("linked"), self.merged_worktree("plain")
        self.target = layout.write(self.ws / "apps" / "shared-packages" / "keep.txt").parent
        self.inside = self.wt / "vendor" / "deep"      # vendor/ is ignored, so git calls it clean
        self.inside.mkdir(parents=True)

    def test_the_link_is_named_and_the_folder_behind_it_survives(self) -> None:
        self.link(self.inside / "packages", self.target)
        items = self.items()
        self.assert_kept(items, "linked", "protected")
        self.assertIn("vendor/deep/packages", items["wt:Uploadarr:Uploadarr-linked"]["note"])

        approved = self.apply("wt:Uploadarr:Uploadarr-linked")
        self.assertEqual(3, approved.returncode, approved.stdout + approved.stderr)
        res = self.prune()
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertTrue((self.target / "keep.txt").is_file(), res.stdout)
        self.assertTrue((self.inside / "packages").exists(), "the link itself is left alone too")
        self.assertFalse(self.plain.exists(), res.stdout)

    def test_a_link_with_a_missing_target_is_refused_too(self) -> None:
        self.link(self.inside / "gone", self.target)
        (self.target / "keep.txt").unlink()
        self.target.rmdir()
        items = self.items()
        self.assert_kept(items, "linked", "protected")
        self.assertIn("vendor/deep/gone", items["wt:Uploadarr:Uploadarr-linked"]["note"])

    def test_a_link_to_a_file_does_not_count(self) -> None:
        try:
            os.symlink(self.target / "keep.txt", self.inside / "one-file")
        except OSError:
            self.skipTest("cannot create a file link on this platform")
        self.assertEqual("remove", self.items()["wt:Uploadarr:Uploadarr-linked"]["action"])


@unittest.skipUnless(layout.BASH and layout.GIT, "requires bash and git")
class BranchNamePrefixTests(GuardCase):
    """fix/notes is not in use because a worktree has fix/notes-ui checked out."""

    def setUp(self) -> None:
        super().setUp()
        layout.git(self.repo, "worktree", "add", "--quiet", "-b", "fix/notes-ui",
                   str(self.ws / "_worktrees" / "Uploadarr-notes-ui"), "origin/dev")

    def test_a_merged_branch_with_a_longer_twin_is_deleted(self) -> None:
        layout.git(self.repo, "branch", "fix/notes", "origin/dev")
        res = self.apply("br:Uploadarr:fix/notes")
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertFalse(self.has_branch("fix/notes"))
        self.assertTrue(self.has_branch("fix/notes-ui"))

    def test_an_unmerged_branch_with_a_longer_twin_is_still_listed(self) -> None:
        layout.git(self.repo, "switch", "--quiet", "-c", "fix/notes")
        layout.write(self.repo / "notes.txt")
        layout.git(self.repo, "add", "-A")
        self.factory.commit(self.repo, "notes")
        layout.git(self.repo, "switch", "--quiet", "dev")
        items = self.items()
        self.assertIn("br:Uploadarr:fix/notes", items)
        self.assertEqual("keep", items["br:Uploadarr:fix/notes"]["action"])


@unittest.skipUnless(layout.BASH and layout.GIT, "requires bash and git")
class IgnoredSecretFilesTests(GuardCase):
    """Git does not count ignored files as changes, so the person who approves a removal must see
    which secret files go with it: by name, never by content."""

    ITEM = "wt:Uploadarr:Uploadarr-secret"

    def setUp(self) -> None:
        super().setUp()
        self.wt = self.merged_worktree("secret")
        layout.add_exclude(self.repo, ".env", "*.pem", "id_ed25519", "*.log")

    def secret_files(self, out: str) -> str:
        row = next(line for line in out.splitlines() if line.startswith(f"@@ITEM\t{self.ITEM}\t"))
        return row.split("\t")[21]

    def test_the_scan_names_the_files_and_never_shows_what_is_in_them(self) -> None:
        for name in (".env", "backend/server.pem", "\u00fcbung/.env", "id_ed25519"):
            layout.write(self.wt / name, "do-not-print\n")
        layout.write(self.wt / "debug.log", "do-not-print\n")
        res = subprocess.run((layout.BASH, str(CLEAN_SCRIPT), "--root", str(self.ws), "--check",
                              "--no-fetch", "--no-gh"),
                             capture_output=True, env=self.env(), check=False)
        out = res.stdout.decode("utf-8")
        self.assertEqual({".env", "backend/server.pem", "\u00fcbung/.env", "id_ed25519"},
                         set(self.secret_files(out).split(", ")))
        self.assertNotIn("do-not-print", out)

    def test_no_secret_files_is_an_empty_field(self) -> None:
        layout.write(self.wt / "debug.log")
        self.assertEqual("", self.secret_files(self.scan().stdout))

    def test_a_secret_file_that_came_after_the_approval_stops_the_removal(self) -> None:
        scan = self.scan()
        layout.write(self.wt / ".env")
        res = self.apply(self.ITEM, scan=scan)
        self.assertEqual(4, res.returncode, res.stdout + res.stderr)
        self.assertTrue((self.wt / ".env").is_file())

    def test_the_approval_table_has_the_column(self) -> None:
        text = " ".join(COMMAND_FILE.read_text(encoding="utf-8").split())
        self.assertIn("| Class | Ignored secret files | Evidence |", text)


@unittest.skipUnless(layout.BASH and layout.GIT, "requires bash and git")
class LeftoverFolderTests(GuardCase):
    """Folders without git can be approved for removal too."""

    def test_secret_files_are_named_and_a_new_one_stops_the_removal(self) -> None:
        orphan, remnant = self.ws / "old-scratch", self.repo / ".claude" / "worktrees" / "gone"
        for folder in (orphan, remnant):
            layout.write(folder / "conf" / ".env", "do-not-print\n")
            layout.write(folder / "readme.txt")
        layout.write(self.ws / "empty-scratch" / "readme.txt")
        scan = self.scan()
        self.assertNotIn("do-not-print", scan.stdout)
        rows = {row[1]: row for row in (line.split("\t") for line in scan.stdout.splitlines())
                if row[0] == "@@ITEM"}
        for item_id in ("od:old-scratch", "sw:Uploadarr:.claude/worktrees/gone"):
            self.assertEqual(("approve", "yes", "conf/.env"),
                             (rows[item_id][7], rows[item_id][16], rows[item_id][21]))
        self.assertEqual(("no", ""), (rows["od:empty-scratch"][16], rows["od:empty-scratch"][21]))

        layout.write(orphan / "conf" / "server.pem")
        res = self.apply("od:old-scratch", scan=scan)
        self.assertEqual(4, res.returncode, res.stdout + res.stderr)
        self.assertTrue((orphan / "conf" / "server.pem").is_file())

    def test_removing_a_folder_leaves_what_is_behind_a_link_in_it(self) -> None:
        target = layout.write(self.ws / "apps" / "shared-packages" / "keep.txt").parent
        orphan = layout.write(self.ws / "old-scratch" / "readme.txt").parent
        self.link(orphan / "packages", target)
        res = self.apply("od:old-scratch")
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertFalse(orphan.exists())
        self.assertTrue((target / "keep.txt").is_file())


@unittest.skipUnless(layout.BASH and layout.GIT, "requires bash and git")
class DecisionsFileTests(GuardCase):
    def setUp(self) -> None:
        super().setUp()
        self.mocks = layout.write(self.ws / "design-mocks" / "notes.txt").parent

    def run_apply(self, text: str, *extra: str, newline: str = "\n") -> subprocess.CompletedProcess[str]:
        path = self.base / "decisions.tsv"
        path.write_text(text, encoding="utf-8", newline=newline)
        return self.bash(CLEAN_SCRIPT, "--root", str(self.ws), "--apply", "--decisions", str(path),
                         "--no-fetch", "--no-gh", *extra)

    def test_a_row_without_a_fingerprint_is_refused(self) -> None:
        header = (f"# clean-workspace-decisions v1\n# scan_id: {layout.parse_scan_id(self.scan().stdout)}\n"
                  "# approved_by: Test User\n# approved_at: 2026-12-25T00:00:00Z\n")
        for newline in ("\n", "\r\n"):
            for row in ("od:design-mocks\tremove\n", "od:design-mocks\tremove\t\tscratch\n"):
                with self.subTest(row=row, newline=newline):
                    res = self.run_apply(header + row, newline=newline)
                    self.assertEqual(3, res.returncode, res.stdout + res.stderr)
                    self.assertIn("no fingerprint", res.stderr)
                    self.assertTrue(self.mocks.is_dir())

    def test_the_example_of_the_command_file_is_accepted(self) -> None:
        text = COMMAND_FILE.read_text(encoding="utf-8")
        block = re.search(r"^   ```\n(   # clean-workspace-decisions v1\n.*?)^   ```$", text, re.DOTALL | re.MULTILINE)
        assert block is not None
        example = re.sub(r"^   ", "", block.group(1), flags=re.MULTILINE)
        scan = self.scan().stdout
        example = re.sub(r"<scan_id[^>]*>", layout.parse_scan_id(scan), example)
        example = example.replace("<human>", "Test User")
        example = re.sub(r"<UTC[^>]*>", datetime.now(timezone.utc).isoformat(), example)
        example = example.replace("<fingerprint>", layout.parse_items(scan)["od:design-mocks"]["fp"])
        res = self.run_apply(example, "--dry-run")
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertIn("dry-run: would remove", res.stdout)
        self.assertTrue(self.mocks.is_dir())


if __name__ == "__main__":
    unittest.main()
