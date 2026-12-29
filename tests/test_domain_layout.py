"""Domain-layout coverage for the workspace tooling.

The AutomationNexus workspace root moves from flat clones (<root>/<repo>) to domain folders
(<root>/<domain>/<repo>, worktrees in <root>/_worktrees/, a root marker file
.an-workspace-root). During the transition both layouts coexist, one repo at a time, so
these fixtures build temp roots with fake git repos and prove that:

- clean-workspace.sh finds repos at the flat AND the domain path, never offers a domain
  folder, _worktrees/ or a desk's CLAUDE.md/.claude as an orphan, classifies worktrees in
  _worktrees/ like any other, and still refuses to remove anything protected -- including any
  leftover folder that holds git checkouts below its top level (a case-variant or typo'd
  domain folder, apps/<group>/<clone>, _worktrees/<dir>/<worktree>), at scan time and again
  at apply time;
- all three tools refuse a domain folder as the workspace root, however it was picked (a stray
  marker inside platform/, an explicit root, a folder whose parent holds the marker);
- sync-workspace.sh finds the root by marker, removes a file the canonical source dropped
  (with a backup, gated behind --force), leaves every other local file alone, and renders a
  domain desk only into a folder that already exists;
- validate-governance.py resolves a repo at either path and checks sync drift with the same
  managed set as the sync script.

Everything runs in temp dirs; nothing here touches the real workspace.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
CLEAN_SCRIPT = ROOT / "scripts" / "clean-workspace.sh"
SYNC_SCRIPT = ROOT / "scripts" / "sync-workspace.sh"
VALIDATOR_PATH = ROOT / "scripts" / "validate-governance.py"

BASH = shutil.which("bash")
GIT = shutil.which("git")

ORG_URL = "https://github.com/AutomationNexus/.github.git"
NOW_DATE = "2026-12-06T12:00:00+00:00"
DOMAINS = ("platform", "cognitivesystems", "apps")
ITEM_FIELDS = (
    "id", "kind", "repo", "sugg", "path", "state", "action", "branch", "tip", "age",
    "on_remote", "pr_state", "pr_number", "dirty", "ignored", "sensitive", "size", "mtime",
    "fp", "note",
)


def _load_validator() -> Any:
    spec = importlib.util.spec_from_file_location("validate_governance_layout", VALIDATOR_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


VALIDATOR = _load_validator()


def git(cwd: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    full_env = os.environ.copy()
    if env:
        full_env.update(env)
    return subprocess.run(("git", *args), cwd=cwd, check=True, text=True, capture_output=True, env=full_env)


def write(path: Path, text: str = "x\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, newline="\n")
    return path


def make_dir_link(link: Path, target: Path) -> bool:
    """A directory link at LINK pointing to TARGET: an NTFS junction on Windows (needs no
    privilege, and bash's [ -L ] is true for it), a symlink elsewhere. False when the platform
    refuses, so the caller can skip."""
    if os.name == "nt":
        res = subprocess.run(("cmd", "/c", "mklink", "/J", str(link), str(target)),
                             capture_output=True, text=True, check=False)
        return res.returncode == 0 and link.exists()
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        return False
    return True


def remove_dir_link(link: Path) -> None:
    """Remove the link itself, never what it points at (a junction goes with rmdir, a symlink
    with unlink)."""
    try:
        os.rmdir(link)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(link)


def add_exclude(repo: Path, *patterns: str) -> None:
    """git-ignore PATTERNS in every worktree of REPO (the shared info/exclude)."""
    with (repo / ".git" / "info" / "exclude").open("a", newline="\n") as fh:
        for pattern in patterns:
            fh.write(pattern + "\n")


def init_github_clone(dest: Path, url: str = ORG_URL) -> Path:
    """A minimal stand-in for the org's .github clone: enough for the root identity check."""
    dest.mkdir(parents=True, exist_ok=True)
    git(dest, "init", "--quiet")
    git(dest, "remote", "add", "origin", url)
    return dest


def make_desk(folder: Path) -> None:
    """A domain (or root) desk: its CLAUDE.md and .claude/."""
    write(folder / "CLAUDE.md", "# desk\n")
    write(folder / ".claude" / "settings.json", "{}\n")


def tool_env(base: Path, home: Path) -> dict[str, str]:
    e = os.environ.copy()
    e.update({"GIT_CONFIG_NOSYSTEM": "1", "HOME": str(home), "TMPDIR": str(base)})
    return e


def run_bash(env: dict[str, str], script: Path, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        (BASH, str(script), *args), cwd=cwd or ROOT, text=True, capture_output=True, env=env, check=False,
    )


class ToolEnv:
    """Shared environment plumbing for the subprocess-driven fixtures (needs .base and .home)."""

    base: Path
    home: Path

    def env(self) -> dict[str, str]:
        return tool_env(self.base, self.home)

    def bash(self, script: Path, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        return run_bash(self.env(), script, *args, cwd=cwd)


def parse_items(out: str) -> dict[str, dict[str, str]]:
    items: dict[str, dict[str, str]] = {}
    for line in out.splitlines():
        if line.startswith("@@ITEM\t"):
            rec = dict(zip(ITEM_FIELDS, line.split("\t")[1:], strict=False))
            items[rec["id"]] = rec
    return items


def parse_scan_id(out: str) -> str:
    for line in out.splitlines():
        if line.startswith("@@CLEANWS\t"):
            for field in line.split("\t"):
                if field.startswith("scan_id="):
                    return field.split("=", 1)[1]
    raise AssertionError("no @@CLEANWS marker in output:\n" + out)


def marker_field(out: str, key: str) -> str:
    for line in out.splitlines():
        if line.startswith("@@CLEANWS\t"):
            for field in line.split("\t"):
                if field.startswith(key + "="):
                    return field.split("=", 1)[1]
    raise AssertionError(f"no {key}= in @@CLEANWS marker:\n{out}")


class RepoFactory:
    """Real (tiny) git repos with a bare origin, so branch/merge/remote logic is exercised."""

    def __init__(self, base: Path) -> None:
        self.base = base

    def commit(self, repo: Path, message: str) -> None:
        git(repo, "commit", "--quiet", "-m", message,
            env={"GIT_AUTHOR_DATE": NOW_DATE, "GIT_COMMITTER_DATE": NOW_DATE})

    def clone(self, dest: Path, origin_name: str) -> Path:
        origin = self.base / "origins" / f"{origin_name}.git"
        origin.parent.mkdir(parents=True, exist_ok=True)
        git(self.base, "init", "--bare", "--quiet", "-b", "dev", str(origin))
        dest.parent.mkdir(parents=True, exist_ok=True)
        git(self.base, "clone", "--quiet", str(origin), str(dest))
        git(dest, "config", "core.autocrlf", "false")   # keep fixture files byte-stable on Windows
        git(dest, "config", "user.name", "Test User")
        git(dest, "config", "user.email", "test@example.com")
        write(dest / "file.txt", f"{origin_name}\n")
        git(dest, "add", "-A")
        self.commit(dest, f"{origin_name} init")
        git(dest, "push", "--quiet", "-u", "origin", "dev")
        return dest

    def branch_worktree(self, repo: Path, branch: str, wt: Path, merge_into_dev: bool) -> None:
        git(repo, "switch", "--quiet", "-c", branch)
        write(repo / f"{branch}.txt", f"{branch}\n")
        git(repo, "add", "-A")
        self.commit(repo, branch)
        git(repo, "push", "--quiet", "-u", "origin", branch)
        git(repo, "switch", "--quiet", "dev")
        if merge_into_dev:
            git(repo, "merge", "--quiet", "--no-ff", "-m", f"merge {branch}", branch)
            git(repo, "push", "--quiet", "origin", "dev")
        wt.parent.mkdir(parents=True, exist_ok=True)
        # an old entry in logs/HEAD: a worktree made less than a day ago counts as in use
        git(repo, "worktree", "add", "--quiet", str(wt), branch, env={"GIT_COMMITTER_DATE": NOW_DATE})


def org_github_clone(factory: RepoFactory, dest: Path) -> Path:
    """A real, committed clone of the org .github repo (origin URL pointed at the org) with a
    copy of the scripts dropped in locally and git-ignored, so the clone itself stays clean."""
    clone = factory.clone(dest, ".github")
    git(clone, "remote", "set-url", "origin", ORG_URL)
    with (clone / ".git" / "info" / "exclude").open("a", newline="\n") as fh:
        fh.write("scripts/\n")
    shutil.copytree(CLEAN_SCRIPT.parent, clone / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    return clone


def build_domain_root(ws: Path) -> None:
    """Marker, root desk, and the three domain desks (CLAUDE.md + .claude/ each)."""
    ws.mkdir(parents=True, exist_ok=True)
    write(ws / ".an-workspace-root", "")
    make_desk(ws)
    for d in DOMAINS:
        make_desk(ws / d)


# ---------------------------------------------------------------------------
# clean-workspace.sh --check on a transitional layout (one shared scan)
# ---------------------------------------------------------------------------

@unittest.skipUnless(BASH and GIT, "requires bash and git")
class CleanScanDomainLayoutTests(unittest.TestCase, ToolEnv):
    """One layout, scanned once: a domain repo, a flat repo, a duplicate flat twin, worktrees
    in _worktrees/, and every kind of leftover that must (or must not) be flagged."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls._tmp.name)
        cls.home = cls.base / "home"
        cls.home.mkdir()
        cls.ws = cls.base / "ws"
        build_domain_root(cls.ws)
        factory = RepoFactory(cls.base)

        org_github_clone(factory, cls.ws / "platform" / ".github")
        cls.domain_repo = factory.clone(cls.ws / "apps" / "Uploadarr", "Uploadarr")
        cls.flat_repo = factory.clone(cls.ws / "MediaRefinery", "MediaRefinery")
        factory.clone(cls.ws / "Uploadarr", "Uploadarr-flat-twin")   # second clone of Uploadarr

        factory.branch_worktree(cls.domain_repo, "feature-merged",
                                cls.ws / "_worktrees" / "Uploadarr-merged", merge_into_dev=True)
        factory.branch_worktree(cls.flat_repo, "feature-pending",
                                cls.ws / "_worktrees" / "MediaRefinery-pending", merge_into_dev=False)

        write(cls.ws / "apps" / "scratch-loose" / "notes.txt")
        write(cls.ws / "_worktrees" / "loose-artifact" / "notes.txt")
        init_github_clone(cls.ws / "_worktrees" / "lost-checkout")   # a checkout git does not know

        cls.scan = run_bash(tool_env(cls.base, cls.home), CLEAN_SCRIPT, "--root", str(cls.ws),
                            "--check", "--format", "tsv", "--no-fetch", "--no-gh")
        cls.items = parse_items(cls.scan.stdout)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_scan_succeeds(self) -> None:
        self.assertEqual(0, self.scan.returncode, self.scan.stdout + self.scan.stderr)
        self.assertTrue(self.items, self.scan.stdout)

    def test_structural_folders_are_never_orphan_candidates(self) -> None:
        offered = {i for i, rec in self.items.items() if rec["kind"] in ("orphan", "orphan-link")}
        for name in (*DOMAINS, "_worktrees"):
            self.assertNotIn(f"od:{name}", self.items)
        # Only the three planted leftovers show up under od:, nothing structural.
        self.assertEqual(
            {"od:apps/scratch-loose", "od:_worktrees/loose-artifact", "od:_worktrees/lost-checkout"},
            offered,
        )

    def test_desk_files_are_not_orphans(self) -> None:
        for item_id in self.items:
            self.assertNotIn("CLAUDE.md", item_id)
            self.assertNotIn(".claude", item_id)
            self.assertNotIn(".an-workspace-root", item_id)

    def test_repos_found_at_flat_and_domain_paths(self) -> None:
        # Uploadarr lives at apps/Uploadarr, MediaRefinery at the flat root; both are scanned.
        self.assertIn("wt:Uploadarr:Uploadarr-merged", self.items)
        self.assertIn("br:Uploadarr:feature-merged", self.items)
        self.assertIn("wt:MediaRefinery:MediaRefinery-pending", self.items)

    def test_worktrees_in_worktrees_dir_classified_as_before(self) -> None:
        merged = self.items["wt:Uploadarr:Uploadarr-merged"]
        self.assertEqual(("merged", "remove"), (merged["state"], merged["action"]))
        pending = self.items["wt:MediaRefinery:MediaRefinery-pending"]
        self.assertEqual(("pending", "approve"), (pending["state"], pending["action"]))

    def test_leftovers_inside_domain_and_worktrees_are_flagged(self) -> None:
        for item_id in ("od:apps/scratch-loose", "od:_worktrees/loose-artifact"):
            with self.subTest(item=item_id):
                self.assertEqual(("orphan", "approve"),
                                 (self.items[item_id]["state"], self.items[item_id]["action"]))

    def test_unregistered_checkout_in_worktrees_dir_is_report_only(self) -> None:
        rec = self.items["od:_worktrees/lost-checkout"]
        self.assertEqual(("protected", "keep"), (rec["state"], rec["action"]))

    def test_duplicate_flat_twin_is_reported_not_scanned(self) -> None:
        rec = self.items["dup:Uploadarr:Uploadarr"]
        self.assertEqual(("duplicate", "keep"), (rec["kind"], rec["action"]))
        self.assertIn("apps/Uploadarr", rec["note"])
        # The domain path won: the repo's worktrees were read from apps/Uploadarr.
        self.assertIn("wt:Uploadarr:Uploadarr-merged", self.items)

    def test_nothing_is_ever_offered_for_the_clones_themselves(self) -> None:
        for item_id, rec in self.items.items():
            if rec["action"] in ("remove", "approve"):
                self.assertTrue(item_id.startswith(("wt:", "br:", "od:", "sw:")), item_id)
                self.assertNotEqual("clone", rec["kind"], item_id)

    def test_root_found_from_marker_when_run_from_the_platform_clone(self) -> None:
        script = self.ws / "platform" / ".github" / "scripts" / "clean-workspace.sh"
        res = self.bash(script, "--check", "--format", "tsv", "--no-fetch", "--no-gh",
                       cwd=self.ws / "platform" / ".github")
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        root = marker_field(res.stdout, "root")
        self.assertEqual("ws", Path(root).name, root)
        self.assertEqual(set(self.items), set(parse_items(res.stdout)))


# ---------------------------------------------------------------------------
# clean-workspace.sh --verify and root detection (no commits needed)
# ---------------------------------------------------------------------------

@unittest.skipUnless(BASH and GIT, "requires bash and git")
class CleanVerifyAndRootTests(unittest.TestCase, ToolEnv):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.ws = self.base / "ws"
        build_domain_root(self.ws)
        gh = init_github_clone(self.ws / "platform" / ".github")
        shutil.copytree(CLEAN_SCRIPT.parent, gh / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        (self.ws / "apps" / "Uploadarr" / ".git").mkdir(parents=True)
        (self.ws / "MediaRefinery" / ".git").mkdir(parents=True)   # still flat
        write(self.ws / "_worktrees" / "Uploadarr-x" / ".git", "gitdir: nowhere\n")
        self.script = gh / "scripts" / "clean-workspace.sh"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def verify(self, *extra: str) -> subprocess.CompletedProcess[str]:
        return self.bash(self.script, "--verify", *extra, cwd=self.ws / "platform" / ".github")

    def test_verify_is_clean_on_the_target_layout(self) -> None:
        res = self.verify()
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertIn("clean=yes", res.stdout)

    def test_verify_flags_extras_in_root_domains_and_worktrees(self) -> None:
        write(self.ws / "junk" / "a.txt")
        write(self.ws / "apps" / "scratch" / "a.txt")
        write(self.ws / "_worktrees" / "loose" / "a.txt")
        res = self.verify()
        self.assertEqual(1, res.returncode, res.stdout + res.stderr)
        self.assertIn("clean=no", res.stdout)
        extras = [ln for ln in res.stdout.splitlines() if ln.startswith("@@VERIFY")][0].split("extras=")[1]
        self.assertEqual({"junk", "apps/scratch", "_worktrees/loose"}, set(extras.split(", ")))

    def test_marker_locates_the_root_above_a_domain_clone(self) -> None:
        write(self.ws / "junk" / "a.txt")   # only visible if the root is ws, not platform/
        res = self.verify()
        self.assertEqual(1, res.returncode, res.stdout + res.stderr)
        self.assertIn("junk", res.stdout)

    def test_without_marker_a_clone_in_a_domain_folder_still_finds_the_root(self) -> None:
        (self.ws / ".an-workspace-root").unlink()
        write(self.ws / "junk" / "a.txt")
        res = self.verify()
        self.assertEqual(1, res.returncode, res.stdout + res.stderr)
        self.assertIn("junk", res.stdout)

    def test_without_marker_a_flat_clone_falls_back_to_its_parent(self) -> None:
        flat = self.base / "flat"
        flat.mkdir()
        write(flat / "CLAUDE.md", "# root\n")
        gh = init_github_clone(flat / ".github")
        shutil.copytree(CLEAN_SCRIPT.parent, gh / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        write(flat / "junk" / "a.txt")
        res = self.bash(gh / "scripts" / "clean-workspace.sh", "--verify", cwd=gh)
        self.assertEqual(1, res.returncode, res.stdout + res.stderr)
        self.assertIn("junk", res.stdout)

    def test_marker_alone_does_not_vouch_for_a_root(self) -> None:
        bare = self.base / "bare"
        write(bare / ".an-workspace-root", "")
        write(bare / "CLAUDE.md", "# root\n")
        res = self.bash(self.script, "--root", str(bare), "--verify")
        self.assertEqual(2, res.returncode, res.stdout + res.stderr)
        self.assertIn("does not look like", res.stderr)

    def test_root_accepts_the_platform_github_clone_with_explicit_root(self) -> None:
        res = self.bash(self.script, "--root", str(self.ws), "--verify")
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)

    def test_a_domain_folder_cannot_be_the_root(self) -> None:
        res = self.bash(self.script, "--root", str(self.ws / "apps"), "--verify")
        self.assertEqual(2, res.returncode, res.stdout + res.stderr)

    def test_platform_holding_the_github_clone_cannot_be_the_root_via_explicit_root(self) -> None:
        # platform/ passes the identity check (it holds .github and its desk's CLAUDE.md), so
        # only the domain-folder rule stops it.
        res = self.bash(self.script, "--root", str(self.ws / "platform"), "--verify")
        self.assertEqual(2, res.returncode, res.stdout + res.stderr)
        self.assertIn("domain folder", res.stderr)

    def test_a_stray_marker_inside_platform_cannot_make_platform_the_root(self) -> None:
        write(self.ws / "platform" / ".an-workspace-root", "")
        res = self.verify()   # the script lives in platform/.github: the nearest marker is now platform/
        self.assertEqual(2, res.returncode, res.stdout + res.stderr)
        self.assertIn("domain folder", res.stderr)

    def test_a_folder_inside_the_marker_root_cannot_be_the_root(self) -> None:
        other = self.ws / "other"
        init_github_clone(other / ".github")
        write(other / "CLAUDE.md", "# desk\n")
        res = self.bash(self.script, "--root", str(other), "--verify")
        self.assertEqual(2, res.returncode, res.stdout + res.stderr)
        self.assertIn("its parent holds", res.stderr)


# ---------------------------------------------------------------------------
# clean-workspace.sh --apply on the domain layout (fresh fixture per test)
# ---------------------------------------------------------------------------

class ApplyMixin(ToolEnv):
    """scan / write a decisions file / --apply against self.ws (needs .base, .home, .ws)."""

    ws: Path

    def scan(self) -> subprocess.CompletedProcess[str]:
        return self.bash(CLEAN_SCRIPT, "--root", str(self.ws), "--check", "--format", "tsv",
                        "--no-fetch", "--no-gh")

    def write_decisions(self, scan_id: str, rows: list[tuple[str, str]]) -> Path:
        lines = [
            "# clean-workspace-decisions v1",
            f"# scan_id: {scan_id}",
            "# approved_by: Test User",
            f"# approved_at: {datetime.now(timezone.utc).isoformat()}",
            "# item_id\tdecision\tfingerprint\tnote",
        ]
        lines += [f"{item_id}\tremove\t{fp}\t" for item_id, fp in rows]
        path = self.base / "decisions.tsv"
        path.write_text("\n".join(lines) + "\n", newline="\n")
        return path

    def apply(self, *item_ids: str, scan: subprocess.CompletedProcess[str] | None = None) -> subprocess.CompletedProcess[str]:
        scan = scan or self.scan()
        self.assertEqual(0, scan.returncode, scan.stdout + scan.stderr)
        items = parse_items(scan.stdout)
        # an id the scan does not know gets a dummy fingerprint (the script must refuse it)
        rows = [(item_id, items[item_id]["fp"] if item_id in items else "x") for item_id in item_ids]
        decisions = self.write_decisions(parse_scan_id(scan.stdout), rows)
        return self.bash(CLEAN_SCRIPT, "--root", str(self.ws), "--apply", "--decisions",
                         str(decisions), "--no-fetch", "--no-gh")


@unittest.skipUnless(BASH and GIT, "requires bash and git")
class CleanApplyDomainLayoutTests(ApplyMixin, unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.ws = self.base / "ws"
        build_domain_root(self.ws)
        factory = RepoFactory(self.base)
        org_github_clone(factory, self.ws / "platform" / ".github")
        self.repo = factory.clone(self.ws / "apps" / "Uploadarr", "Uploadarr")
        self.merged_wt = self.ws / "_worktrees" / "Uploadarr-merged"
        factory.branch_worktree(self.repo, "feature-merged", self.merged_wt, merge_into_dev=True)
        self.loose_domain = write(self.ws / "apps" / "scratch-loose" / "notes.txt").parent
        self.loose_wt = write(self.ws / "_worktrees" / "loose-artifact" / "notes.txt").parent
        self.lost = init_github_clone(self.ws / "_worktrees" / "lost-checkout")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def assert_layout_intact(self) -> None:
        for d in DOMAINS:
            self.assertTrue((self.ws / d).is_dir(), d)
            self.assertTrue((self.ws / d / "CLAUDE.md").is_file(), d)
            self.assertTrue((self.ws / d / ".claude").is_dir(), d)
        self.assertTrue((self.ws / "_worktrees").is_dir())
        self.assertTrue((self.ws / ".an-workspace-root").is_file())
        self.assertTrue((self.ws / "CLAUDE.md").is_file())
        self.assertTrue((self.ws / "apps" / "Uploadarr" / ".git").exists())

    def test_apply_removes_worktree_and_branch_of_a_domain_repo(self) -> None:
        res = self.apply("wt:Uploadarr:Uploadarr-merged", "br:Uploadarr:feature-merged")
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertFalse(self.merged_wt.exists())
        self.assertEqual("", git(self.repo, "branch", "--list", "feature-merged").stdout.strip())
        self.assert_layout_intact()

    def test_apply_removes_leftovers_in_domain_folder_and_worktrees_dir_only(self) -> None:
        res = self.apply("od:apps/scratch-loose", "od:_worktrees/loose-artifact")
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertFalse(self.loose_domain.exists())
        self.assertFalse(self.loose_wt.exists())
        self.assertTrue(self.lost.exists())
        self.assertTrue(self.merged_wt.exists())
        self.assert_layout_intact()

    def test_structure_and_unregistered_checkouts_cannot_be_approved(self) -> None:
        scan = self.scan()
        for item_id in ("od:apps", "od:_worktrees", "od:apps/CLAUDE.md", "od:_worktrees/lost-checkout"):
            with self.subTest(item=item_id):
                res = self.apply(item_id, scan=scan)
                self.assertEqual(3, res.returncode, res.stdout + res.stderr)
        self.assertTrue(self.lost.exists())
        self.assert_layout_intact()

    def test_path_traversal_through_a_domain_id_is_rejected(self) -> None:
        outside = self.base / "outside"
        outside.mkdir()
        res = self.apply("od:apps/../../outside")
        self.assertEqual(3, res.returncode, res.stdout + res.stderr)
        self.assertTrue(outside.exists())
        self.assert_layout_intact()

    def test_verify_after_cleanup_is_clean(self) -> None:
        res = self.apply("wt:Uploadarr:Uploadarr-merged", "br:Uploadarr:feature-merged",
                         "od:apps/scratch-loose", "od:_worktrees/loose-artifact")
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        shutil.rmtree(self.lost)   # the fixture's own unregistered checkout (test dir only)
        verify = self.bash(CLEAN_SCRIPT, "--root", str(self.ws), "--verify")
        self.assertEqual(0, verify.returncode, verify.stdout + verify.stderr)
        self.assertIn("clean=yes", verify.stdout)


# ---------------------------------------------------------------------------
# clean-workspace.sh: a leftover that holds git checkouts is never offered for removal
# ---------------------------------------------------------------------------

def build_nested_clone_root(ws: Path, *, apps_clone: bool = True) -> None:
    """A root whose leftovers all hide clones one or more levels down, plus two plain scratch
    folders (the control: those must still be offered). platform/, cognitivesystems/ and
    _worktrees/ exist here, so apps/ is the one layout folder with no lower-case twin: Apps/ can
    exist on a case-insensitive filesystem too. With apps_clone=False it holds only a plain file
    (a case variant with no checkout inside)."""
    ws.mkdir(parents=True, exist_ok=True)
    write(ws / ".an-workspace-root", "")
    make_desk(ws)
    make_desk(ws / "platform")
    make_desk(ws / "cognitivesystems")
    if apps_clone:
        (ws / "Apps" / "Uploadarr" / ".git").mkdir(parents=True)        # case-variant domain
    else:
        write(ws / "Apps" / "notes.txt")                                 # case-variant, no clone
    (ws / "infra" / "ARCRunner" / ".git").mkdir(parents=True)           # not a domain at all
    (ws / "infra" / "LSIOCatalog" / ".git").mkdir(parents=True)
    (ws / "app" / "Uploadarr" / ".git").mkdir(parents=True)             # typo'd domain
    (ws / "cognitivesystems" / "group" / "Proxmox_Systems" / ".git").mkdir(parents=True)
    write(ws / "_worktrees" / "mydir" / "wt-a" / ".git", "gitdir: nowhere\n")
    (ws / "deep" / "a" / "b" / ".git").mkdir(parents=True)              # three levels down
    write(ws / "scratch" / "notes.txt")
    write(ws / "cognitivesystems" / "scratch-loose" / "notes.txt")


PROTECTED_LEFTOVERS = {
    "od:Apps": "1 git checkout",
    "od:infra": "2 git checkout",
    "od:app": "1 git checkout",
    "od:cognitivesystems/group": "1 git checkout",
    "od:_worktrees/mydir": "1 git checkout",
    "od:deep": "1 git checkout",
}


@unittest.skipUnless(BASH and GIT, "requires bash and git")
class CleanNestedCloneScanTests(unittest.TestCase, ToolEnv):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls._tmp.name)
        cls.home = cls.base / "home"
        cls.home.mkdir()
        cls.ws = cls.base / "ws"
        build_nested_clone_root(cls.ws)
        org_github_clone(RepoFactory(cls.base), cls.ws / "platform" / ".github")
        cls.scan = run_bash(tool_env(cls.base, cls.home), CLEAN_SCRIPT, "--root", str(cls.ws),
                            "--check", "--format", "tsv", "--no-fetch", "--no-gh")
        cls.items = parse_items(cls.scan.stdout)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_scan_succeeds(self) -> None:
        self.assertEqual(0, self.scan.returncode, self.scan.stdout + self.scan.stderr)

    def test_every_folder_holding_a_checkout_is_protected_and_never_offered(self) -> None:
        for item_id, count in PROTECTED_LEFTOVERS.items():
            with self.subTest(item=item_id):
                rec = self.items[item_id]
                self.assertEqual(("protected", "keep"), (rec["state"], rec["action"]), rec)
                self.assertIn(count, rec["note"])

    def test_case_variant_domain_folder_is_reported_not_scanned(self) -> None:
        rec = self.items["od:Apps"]
        self.assertIn("letter case", rec["note"])
        self.assertIn("'apps'", rec["note"])
        # its clone is not a scanned repo: no per-repo items, and not listed as a repo either
        self.assertFalse([i for i in self.items if i.startswith(("co:Uploadarr", "br:Uploadarr"))])

    def test_plain_scratch_folders_are_still_offered(self) -> None:
        offered = {i for i, rec in self.items.items() if rec["kind"] == "orphan" and rec["action"] == "approve"}
        self.assertEqual({"od:scratch", "od:cognitivesystems/scratch-loose"}, offered)

    def test_nothing_with_a_checkout_is_offered_in_any_form(self) -> None:
        for item_id, rec in self.items.items():
            if item_id in PROTECTED_LEFTOVERS:
                self.assertNotIn(rec["action"], ("approve", "remove"), item_id)

    def test_domain_folders_themselves_are_still_not_orphans(self) -> None:
        for name in ("platform", "cognitivesystems", "_worktrees"):
            self.assertNotIn(f"od:{name}", self.items)

    def test_verify_lists_all_of_them_as_extras(self) -> None:
        res = self.bash(CLEAN_SCRIPT, "--root", str(self.ws), "--verify")
        self.assertEqual(1, res.returncode, res.stdout + res.stderr)
        extras = [ln for ln in res.stdout.splitlines() if ln.startswith("@@VERIFY")][0].split("extras=")[1]
        expected = {"Apps", "infra", "app", "deep", "scratch",
                    "cognitivesystems/group", "cognitivesystems/scratch-loose", "_worktrees/mydir"}
        self.assertEqual(expected, set(extras.split(", ")))


@unittest.skipUnless(BASH and GIT, "requires bash and git")
class CleanNestedCloneApplyTests(ApplyMixin, unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.ws = self.base / "ws"
        build_nested_clone_root(self.ws)
        org_github_clone(RepoFactory(self.base), self.ws / "platform" / ".github")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_a_decision_naming_a_folder_with_checkouts_is_rejected_and_nothing_is_removed(self) -> None:
        scan = self.scan()
        for item_id in PROTECTED_LEFTOVERS:
            with self.subTest(item=item_id):
                res = self.apply(item_id, scan=scan)
                self.assertEqual(3, res.returncode, res.stdout + res.stderr)
        for clone in (
            self.ws / "Apps" / "Uploadarr", self.ws / "infra" / "ARCRunner",
            self.ws / "infra" / "LSIOCatalog", self.ws / "app" / "Uploadarr",
            self.ws / "cognitivesystems" / "group" / "Proxmox_Systems",
            self.ws / "_worktrees" / "mydir" / "wt-a", self.ws / "deep" / "a" / "b",
        ):
            with self.subTest(clone=clone.relative_to(self.ws).as_posix()):
                self.assertTrue((clone / ".git").exists())

    def test_plain_scratch_is_still_removed(self) -> None:
        res = self.apply("od:scratch", "od:cognitivesystems/scratch-loose")
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertFalse((self.ws / "scratch").exists())
        self.assertFalse((self.ws / "cognitivesystems" / "scratch-loose").exists())
        self.assertTrue((self.ws / "Apps" / "Uploadarr" / ".git").exists())

    def test_a_checkout_that_appears_after_the_scan_stops_the_removal(self) -> None:
        mixed = self.ws / "scratch-mixed"
        write(mixed / "notes.txt")
        (mixed / "sub").mkdir()
        scan = self.scan()
        self.assertEqual("approve", parse_items(scan.stdout)["od:scratch-mixed"]["action"])
        # A checkout moves in below the top level after the human approved the folder. The apply
        # run re-scans first, so it sees the folder as protected now and rejects the decision
        # before removing anything (the per-record check in apply_record is the second line).
        write(mixed / "sub" / ".git", "")
        res = self.apply("od:scratch-mixed", scan=scan)
        self.assertEqual(3, res.returncode, res.stdout + res.stderr)
        self.assertIn("protected", res.stderr)
        self.assertTrue((mixed / "sub" / ".git").exists())
        self.assertTrue((mixed / "notes.txt").exists())

    def test_a_case_variant_folder_cannot_be_removed_even_if_it_holds_no_clone(self) -> None:
        # apps/ is the one layout folder without a lower-case twin in the shared fixture, so the
        # no-clone case variant needs a root of its own: Apps/ holding only a plain file
        self.ws = self.base / "ws-noclone"
        build_nested_clone_root(self.ws, apps_clone=False)
        org_github_clone(RepoFactory(self.base / "noclone"), self.ws / "platform" / ".github")
        res = self.apply("od:Apps")
        self.assertEqual(3, res.returncode, res.stdout + res.stderr)
        self.assertTrue((self.ws / "Apps" / "notes.txt").exists())


# ---------------------------------------------------------------------------
# clean-workspace.sh: nothing is removed while it still holds git work, at any depth
# ---------------------------------------------------------------------------

@unittest.skipUnless(BASH and GIT, "requires bash and git")
class DomainRootCase(ApplyMixin, unittest.TestCase):
    """A fresh domain root: the org .github clone at platform/ and a real Uploadarr clone at
    apps/ whose .claude/ and vendor/ folders are git-ignored (like a real repo's)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.ws = self.base / "ws"
        build_domain_root(self.ws)
        self.factory = RepoFactory(self.base)
        org_github_clone(self.factory, self.ws / "platform" / ".github")
        self.repo = self.factory.clone(self.ws / "apps" / "Uploadarr", "Uploadarr")
        add_exclude(self.repo, ".claude/", "vendor/")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def prune(self) -> subprocess.CompletedProcess[str]:
        return self.bash(CLEAN_SCRIPT, "--root", str(self.ws), "--prune", "--no-fetch", "--no-gh")


@unittest.skipUnless(BASH and GIT, "requires bash and git")
class CleanNestedWorkInsideWorktreeTests(DomainRootCase):
    """`git worktree remove` ignores ignored content when it judges a worktree clean, so a merged
    worktree holding another worktree or a clone under an ignored folder would take that work
    down with it. Such a worktree (and its branch) is protected, for --apply and --prune alike."""

    def setUp(self) -> None:
        super().setUp()
        # 1) a merged worktree holding a registered, dirty worktree under its ignored .claude/
        self.reg_wt = self.ws / "_worktrees" / "Uploadarr-reg"
        self.factory.branch_worktree(self.repo, "reg", self.reg_wt, merge_into_dev=True)
        self.nested_wt = self.reg_wt / ".claude" / "worktrees" / "nested"
        git(self.repo, "worktree", "add", "--quiet", "-b", "nested-work", str(self.nested_wt), "dev")
        self.nested_file = write(self.nested_wt / "wip.txt", "unsaved\n")
        # 2) a merged worktree holding a full clone under an ignored folder
        self.clone_wt = self.ws / "_worktrees" / "Uploadarr-clone"
        self.factory.branch_worktree(self.repo, "withclone", self.clone_wt, merge_into_dev=True)
        self.inner = self.clone_wt / "vendor" / "Clone"
        git(self.base, "clone", "--quiet", str(self.base / "origins" / "Uploadarr.git"), str(self.inner))
        self.inner_file = write(self.inner / "unpushed.txt", "unpushed work\n")
        # 3) the control: a plain merged worktree, which is still removable
        self.plain_wt = self.ws / "_worktrees" / "Uploadarr-plain"
        self.factory.branch_worktree(self.repo, "plain", self.plain_wt, merge_into_dev=True)

    def branches(self) -> set[str]:
        out = git(self.repo, "branch", "--format=%(refname:short)").stdout
        return {ln.strip() for ln in out.splitlines() if ln.strip()}

    def assert_nested_work_intact(self) -> None:
        for path in (self.reg_wt, self.clone_wt, self.nested_file, self.inner_file, self.inner / ".git"):
            self.assertTrue(path.exists(), path)
        listing = git(self.repo, "worktree", "list", "--porcelain").stdout.replace("\\", "/")
        self.assertIn("/.claude/worktrees/nested", listing)
        self.assertTrue({"reg", "withclone", "nested-work"} <= self.branches(), self.branches())

    def test_scan_protects_a_worktree_holding_nested_work_and_its_branch(self) -> None:
        scan = self.scan()
        self.assertEqual(0, scan.returncode, scan.stdout + scan.stderr)
        items = parse_items(scan.stdout)
        for wt_id, br_id in (("wt:Uploadarr:Uploadarr-reg", "br:Uploadarr:reg"),
                             ("wt:Uploadarr:Uploadarr-clone", "br:Uploadarr:withclone")):
            with self.subTest(item=wt_id):
                rec = items[wt_id]
                self.assertEqual(("protected", "keep"), (rec["state"], rec["action"]), rec)
                self.assertIn("nested", rec["note"])
            with self.subTest(item=br_id):
                rec = items[br_id]
                self.assertEqual(("protected", "keep"), (rec["state"], rec["action"]), rec)
        nested = [r for r in items.values() if r["path"].replace("\\", "/").endswith("/.claude/worktrees/nested")]
        self.assertEqual(1, len(nested), nested)
        self.assertEqual("keep", nested[0]["action"], nested[0])
        plain = items["wt:Uploadarr:Uploadarr-plain"]
        self.assertEqual(("merged", "remove"), (plain["state"], plain["action"]), plain)

    def test_apply_refuses_the_worktrees_and_branches_and_deletes_nothing(self) -> None:
        scan = self.scan()
        for item_id in ("wt:Uploadarr:Uploadarr-reg", "wt:Uploadarr:Uploadarr-clone",
                        "br:Uploadarr:reg", "br:Uploadarr:withclone"):
            with self.subTest(item=item_id):
                res = self.apply(item_id, scan=scan)
                self.assertEqual(3, res.returncode, res.stdout + res.stderr)
                self.assertIn("protected", res.stderr)
        self.assert_nested_work_intact()

    def test_plain_merged_worktree_is_still_removed_and_the_nested_work_stays(self) -> None:
        res = self.apply("wt:Uploadarr:Uploadarr-plain", "br:Uploadarr:plain")
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertFalse(self.plain_wt.exists())
        self.assertNotIn("plain", self.branches())
        self.assert_nested_work_intact()

    def test_prune_removes_the_plain_worktree_only(self) -> None:
        res = self.prune()
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertFalse(self.plain_wt.exists())
        self.assert_nested_work_intact()


@unittest.skipUnless(BASH and GIT, "requires bash and git")
class CleanStrayNestedCheckoutTests(DomainRootCase):
    """A directory under <repo>/.claude/worktrees/ that git does not know is a remnant only when
    nothing inside it, at any depth, is a git repository."""

    def setUp(self) -> None:
        super().setUp()
        self.stray_base = self.repo / ".claude" / "worktrees"
        self.deep = self.stray_base / "leftover"
        clone2 = self.deep / "sub" / "Clone2"
        clone2.mkdir(parents=True)
        git(clone2, "init", "--quiet")
        write(clone2 / "unpushed.txt", "unpushed work\n")
        self.topgit = self.stray_base / "topgit"
        write(self.topgit / ".git", "gitdir: nowhere\n")
        self.plain = write(self.stray_base / "plain" / "notes.txt").parent

    def test_scan_protects_a_remnant_with_a_clone_below_its_top_level(self) -> None:
        scan = self.scan()
        self.assertEqual(0, scan.returncode, scan.stdout + scan.stderr)
        items = parse_items(scan.stdout)
        for name in ("leftover", "topgit"):
            with self.subTest(stray=name):
                rec = items[f"sw:Uploadarr:.claude/worktrees/{name}"]
                self.assertEqual(("protected", "keep"), (rec["state"], rec["action"]), rec)
                self.assertIn("git checkout", rec["note"])
        plain = items["sw:Uploadarr:.claude/worktrees/plain"]
        self.assertEqual(("stray", "approve"), (plain["state"], plain["action"]), plain)

    def test_apply_refuses_them_and_still_removes_the_plain_remnant(self) -> None:
        scan = self.scan()
        for name in ("leftover", "topgit"):
            with self.subTest(stray=name):
                res = self.apply(f"sw:Uploadarr:.claude/worktrees/{name}", scan=scan)
                self.assertEqual(3, res.returncode, res.stdout + res.stderr)
        self.assertTrue((self.deep / "sub" / "Clone2" / ".git").exists())
        self.assertTrue((self.deep / "sub" / "Clone2" / "unpushed.txt").exists())
        self.assertTrue((self.topgit / ".git").exists())
        res = self.apply("sw:Uploadarr:.claude/worktrees/plain")
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertFalse(self.plain.exists())
        self.assertTrue((self.deep / "sub" / "Clone2" / ".git").exists())
        self.assertTrue((self.topgit / ".git").exists())


@unittest.skipUnless(BASH and GIT, "requires bash and git")
class CleanDeepCloneAndBareRepoTests(DomainRootCase):
    """No depth limit on the search for git work, and a bare repository counts as git work."""

    def setUp(self) -> None:
        super().setUp()
        for rel in ("backup/a/b/c/Clone", "apps/archive/a/b/c/d/e/Clone"):
            clone = self.ws / rel
            clone.mkdir(parents=True)
            git(clone, "init", "--quiet")
            write(clone / "unpushed.txt", "unpushed work\n")
        git(self.base, "init", "--bare", "--quiet", str(self.ws / "mirror.git"))
        git(self.base, "init", "--bare", "--quiet", str(self.ws / "scratch-with-mirror" / "archives" / "m.git"))
        write(self.ws / "scratch-with-mirror" / "notes.txt")
        self.plain = write(self.ws / "scratch" / "notes.txt").parent
        self.protected = {
            "od:backup": self.ws / "backup" / "a" / "b" / "c" / "Clone" / ".git",
            "od:apps/archive": self.ws / "apps" / "archive" / "a" / "b" / "c" / "d" / "e" / "Clone" / ".git",
            "od:mirror.git": self.ws / "mirror.git" / "HEAD",
            "od:scratch-with-mirror": self.ws / "scratch-with-mirror" / "archives" / "m.git" / "HEAD",
        }

    def test_scan_protects_deep_clones_and_bare_repositories(self) -> None:
        scan = self.scan()
        self.assertEqual(0, scan.returncode, scan.stdout + scan.stderr)
        items = parse_items(scan.stdout)
        for item_id in self.protected:
            with self.subTest(item=item_id):
                rec = items[item_id]
                self.assertEqual(("protected", "keep"), (rec["state"], rec["action"]), rec)
                self.assertIn("1 git checkout", rec["note"])
        offered = {i for i, rec in items.items() if rec["kind"] == "orphan" and rec["action"] == "approve"}
        self.assertEqual({"od:scratch"}, offered)

    def test_apply_refuses_each_of_them_and_still_removes_the_plain_folder(self) -> None:
        scan = self.scan()
        for item_id in self.protected:
            with self.subTest(item=item_id):
                res = self.apply(item_id, scan=scan)
                self.assertEqual(3, res.returncode, res.stdout + res.stderr)
        for item_id, marker in self.protected.items():
            with self.subTest(survives=item_id):
                self.assertTrue(marker.exists(), marker)
        res = self.apply("od:scratch")
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertFalse(self.plain.exists())
        for item_id, marker in self.protected.items():
            with self.subTest(survives_after_cleanup=item_id):
                self.assertTrue(marker.exists(), marker)


class DomainRootLinkCase(DomainRootCase):
    """DomainRootCase plus directory links (junctions on Windows) that are taken down before the
    temp tree is walked -- and also when setUp skips, which never runs tearDown."""

    def setUp(self) -> None:
        super().setUp()
        self._links: list[Path] = []
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(self.drop_links)

    def drop_links(self) -> None:
        while self._links:
            remove_dir_link(self._links.pop())

    def tearDown(self) -> None:
        self.drop_links()
        super().tearDown()

    def link(self, link: Path, target: Path) -> None:
        if not make_dir_link(link, target):
            self.skipTest("cannot create a directory link on this platform")
        self._links.append(link)


@unittest.skipUnless(BASH and GIT, "requires bash and git")
class CleanLinkedStrayTests(DomainRootLinkCase):
    """A link under <repo>/.claude/worktrees/ is a link, not a remnant. The scan used to resolve it
    (norm_path is `cd && pwd -P`), record its TARGET as the stray's path and offer it, and apply
    then deleted the target -- here a tracked src/ and an untracked precious.env."""

    def setUp(self) -> None:
        super().setUp()
        self.src = write(self.repo / "src" / "app.py", "print('tracked')\n").parent
        git(self.repo, "add", "-A")
        self.factory.commit(self.repo, "add src")
        self.precious = write(self.src / "precious.env", "SECRET=1\n")
        self.stray_base = self.repo / ".claude" / "worktrees"
        self.stray_base.mkdir(parents=True)
        self.lnk = self.stray_base / "lnk"
        self.link(self.lnk, self.src)
        self.plain = write(self.stray_base / "plain" / "notes.txt").parent
        self.inner = self.plain / "inner"
        self.link(self.inner, self.src)   # a link INSIDE a plain remnant

    def assert_target_intact(self) -> None:
        self.assertEqual("print('tracked')\n", (self.src / "app.py").read_text())
        self.assertEqual("SECRET=1\n", self.precious.read_text())
        self.assertTrue(self.lnk.exists())

    def test_scan_reports_the_link_as_a_link_and_never_offers_what_it_points_at(self) -> None:
        scan = self.scan()
        self.assertEqual(0, scan.returncode, scan.stdout + scan.stderr)
        items = parse_items(scan.stdout)
        rec = items["sw:Uploadarr:.claude/worktrees/lnk"]
        self.assertEqual(("orphan-link", "orphan-link", "keep"), (rec["kind"], rec["state"], rec["action"]), rec)
        # recorded under its own path, not the resolved one
        self.assertTrue(rec["path"].replace("\\", "/").endswith("/.claude/worktrees/lnk"), rec["path"])
        plain = items["sw:Uploadarr:.claude/worktrees/plain"]
        self.assertEqual(("stray", "approve"), (plain["state"], plain["action"]), plain)
        offered = {i for i, r in items.items() if r["kind"] in ("stray", "orphan") and r["action"] == "approve"}
        self.assertEqual({"sw:Uploadarr:.claude/worktrees/plain"}, offered)

    def test_apply_cannot_remove_the_link_and_the_target_survives(self) -> None:
        res = self.apply("sw:Uploadarr:.claude/worktrees/lnk")
        self.assertEqual(3, res.returncode, res.stdout + res.stderr)
        self.assertIn("not removable", res.stderr)
        self.assert_target_intact()

    def test_a_plain_remnant_is_still_removed_and_a_link_inside_it_is_not_followed(self) -> None:
        res = self.apply("sw:Uploadarr:.claude/worktrees/plain")
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertFalse(self.plain.exists())
        self.assert_target_intact()


@unittest.skipUnless(BASH and GIT, "requires bash and git")
class CleanLinkedStrayContainerTests(DomainRootLinkCase):
    """The same, one level up: <repo>/.claude/worktrees or <repo>/.claude is itself a link into
    the root, so every child of the target used to be offered -- the desk's CLAUDE.md included."""

    def assert_nothing_offered_from_under_the_repo(self, items: dict[str, dict[str, str]], link_id: str) -> None:
        rec = items[link_id]
        self.assertEqual(("orphan-link", "keep"), (rec["kind"], rec["action"]), rec)
        self.assertEqual([], [i for i in items if i.startswith("sw:Uploadarr:.claude/worktrees/")])

    def assert_desk_and_repo_intact(self) -> None:
        self.assertEqual("# desk\n", (self.ws / "platform" / "CLAUDE.md").read_text())
        self.assertTrue((self.ws / "platform" / ".claude" / "settings.json").is_file())
        self.assertTrue((self.ws / "platform" / ".github" / ".git").exists())
        self.assertTrue((self.repo / ".git").exists())

    def test_a_linked_worktrees_folder_offers_nothing_from_its_target(self) -> None:
        (self.repo / ".claude").mkdir()
        self.link(self.repo / ".claude" / "worktrees", self.ws / "platform")
        scan = self.scan()
        self.assertEqual(0, scan.returncode, scan.stdout + scan.stderr)
        self.assert_nothing_offered_from_under_the_repo(parse_items(scan.stdout), "sw:Uploadarr:.claude/worktrees")
        # the id the old scan offered for the desk file must be unknown now
        res = self.apply("sw:Uploadarr:.claude/worktrees/CLAUDE.md")
        self.assertEqual(3, res.returncode, res.stdout + res.stderr)
        self.assert_desk_and_repo_intact()

    def test_a_linked_dot_claude_offers_nothing_from_its_target(self) -> None:
        elsewhere = write(self.ws / "apps" / "elsewhere" / "worktrees" / "orphan-child" / "notes.txt").parents[2]
        self.link(self.repo / ".claude", elsewhere)
        scan = self.scan()
        self.assertEqual(0, scan.returncode, scan.stdout + scan.stderr)
        self.assert_nothing_offered_from_under_the_repo(parse_items(scan.stdout), "sw:Uploadarr:.claude")
        res = self.apply("sw:Uploadarr:.claude/worktrees/orphan-child")
        self.assertEqual(3, res.returncode, res.stdout + res.stderr)
        self.assertTrue((elsewhere / "worktrees" / "orphan-child" / "notes.txt").is_file())
        self.assert_desk_and_repo_intact()


@unittest.skipUnless(BASH and GIT, "requires bash and git")
class CleanPruneSensitiveFilesTests(DomainRootCase):
    """--prune removes without anyone looking at the list, so it leaves a merged worktree that
    holds ignored secrets (.env, keys) alone; --apply, with a human's approval, still may."""

    def setUp(self) -> None:
        super().setUp()
        add_exclude(self.repo, ".env")
        self.sens_wt = self.ws / "_worktrees" / "Uploadarr-sens"
        self.factory.branch_worktree(self.repo, "sens", self.sens_wt, merge_into_dev=True)
        self.secret = write(self.sens_wt / ".env", "SECRET=1\n")
        self.plain_wt = self.ws / "_worktrees" / "Uploadarr-plain"
        self.factory.branch_worktree(self.repo, "plain", self.plain_wt, merge_into_dev=True)

    def test_prune_keeps_the_worktree_with_ignored_secrets_and_still_removes_the_plain_one(self) -> None:
        rec = parse_items(self.scan().stdout)["wt:Uploadarr:Uploadarr-sens"]
        self.assertEqual(("merged", "remove", "yes"), (rec["state"], rec["action"], rec["sensitive"]), rec)
        res = self.prune()
        out = res.stdout + res.stderr
        self.assertEqual(5, res.returncode, out)   # a refusal is not a clean run
        self.assertIn("ignored sensitive files", out)
        self.assertTrue(self.secret.is_file())
        self.assertTrue(self.sens_wt.is_dir())
        self.assertFalse(self.plain_wt.exists())

    def test_apply_with_approval_still_removes_it(self) -> None:
        res = self.apply("wt:Uploadarr:Uploadarr-sens")
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertFalse(self.sens_wt.exists())


@unittest.skipUnless(BASH and GIT, "requires bash and git")
class CleanPruneRecheckTests(DomainRootCase):
    """The scan is minutes old when --prune removes a worktree, so it looks again right before
    (dirty now: kept), and only line-ending noise may be forced away. A `git` shim simulates the
    late edit: one worktree gets a new file the moment the scan has finished (before the re-check),
    the other the moment git is asked to remove it (after the re-check, so only the dropped
    --force can save the file)."""

    SHIM = (
        "#!/bin/sh\n"
        'case "$*" in\n'
        '  *"Uploadarr-recheck status --porcelain"*)\n'
        '    if [ ! -e "$AN_SHIM_DIR/fired-recheck" ] && grep -q "@@PLAN" "$AN_REPORT" 2>/dev/null; then\n'
        '      : > "$AN_SHIM_DIR/fired-recheck"\n'
        '      echo "late edit" > "$AN_LATE_RECHECK"\n'
        "    fi ;;\n"
        '  *"worktree remove"*"Uploadarr-force"*)\n'
        '    if [ ! -e "$AN_SHIM_DIR/fired-force" ]; then\n'
        '      : > "$AN_SHIM_DIR/fired-force"\n'
        '      echo "late edit" > "$AN_LATE_FORCE"\n'
        "    fi ;;\n"
        "esac\n"
        'exec "$AN_REAL_GIT" "$@"\n'
    )

    def setUp(self) -> None:
        super().setUp()
        self.recheck_wt = self.ws / "_worktrees" / "Uploadarr-recheck"
        self.force_wt = self.ws / "_worktrees" / "Uploadarr-force"
        self.plain_wt = self.ws / "_worktrees" / "Uploadarr-plain"
        for branch, wt in (("recheck", self.recheck_wt), ("force", self.force_wt), ("plain", self.plain_wt)):
            self.factory.branch_worktree(self.repo, branch, wt, merge_into_dev=True)
        self.shim_dir = self.base / "shim"
        shim = write(self.shim_dir / "git", self.SHIM)
        shim.chmod(0o755)
        self.report = self.base / "prune-report.txt"

    def shimmed_env(self) -> dict[str, str]:
        env = self.env()
        path_key = next(k for k in env if k.upper() == "PATH")
        env[path_key] = str(self.shim_dir) + os.pathsep + env[path_key]
        env.update({
            "AN_SHIM_DIR": self.shim_dir.as_posix(),
            "AN_REPORT": self.report.as_posix(),
            "AN_REAL_GIT": Path(GIT or "git").as_posix(),
            "AN_LATE_RECHECK": (self.recheck_wt / "late-edit.txt").as_posix(),
            "AN_LATE_FORCE": (self.force_wt / "late-edit.txt").as_posix(),
        })
        return env

    def test_a_worktree_edited_after_the_scan_is_kept_not_force_removed(self) -> None:
        res = run_bash(self.shimmed_env(), CLEAN_SCRIPT, "--root", str(self.ws), "--prune",
                       "--no-fetch", "--no-gh", "--report", str(self.report))
        out = res.stdout + res.stderr
        # the shim must really have fired, or this proves nothing
        self.assertTrue((self.shim_dir / "fired-recheck").exists(), out)
        self.assertTrue((self.shim_dir / "fired-force").exists(), out)
        self.assertEqual(5, res.returncode, out)
        # edited before the re-check: refused, edit and worktree kept
        self.assertIn("dirty now", out)
        self.assertEqual("late edit\n", (self.recheck_wt / "late-edit.txt").read_text())
        # edited after the re-check: without --force git itself refuses, edit and worktree kept
        self.assertEqual("late edit\n", (self.force_wt / "late-edit.txt").read_text())
        self.assertTrue((self.force_wt / ".git").exists())
        # the untouched worktree is still pruned
        self.assertFalse(self.plain_wt.exists())


@unittest.skipUnless(BASH and GIT, "requires bash and git")
class CleanDecisionsAgeTests(ApplyMixin, unittest.TestCase):
    """The age check of a decisions file must not depend on GNU `date -d` (BSD/macOS date errored
    and the check was silently skipped), and a scan_id that cannot be aged is refused."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.ws = self.base / "ws"
        build_domain_root(self.ws)
        org_github_clone(RepoFactory(self.base), self.ws / "platform" / ".github")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def apply_with_scan_id(self, scan_id: str) -> subprocess.CompletedProcess[str]:
        decisions = self.write_decisions(scan_id, [("od:scratch", "x")])
        return self.bash(CLEAN_SCRIPT, "--root", str(self.ws), "--apply", "--decisions", str(decisions),
                         "--no-fetch", "--no-gh")

    def test_an_old_scan_is_refused_with_its_age_and_an_unstamped_one_is_refused_too(self) -> None:
        forty_ago = (datetime.now(timezone.utc) - timedelta(minutes=40)).strftime("%Y%m%dT%H%M%SZ")
        res = self.apply_with_scan_id(f"{forty_ago}-1")
        self.assertEqual(3, res.returncode, res.stdout + res.stderr)
        match = re.search(r"is (\d+) minutes old", res.stderr)
        self.assertIsNotNone(match, res.stderr)
        self.assertTrue(40 <= int(match.group(1)) <= 90, res.stderr)   # the scan itself takes a while
        years_ago = self.apply_with_scan_id("20200101T000000Z-1")
        self.assertEqual(3, years_ago.returncode, years_ago.stdout + years_ago.stderr)
        self.assertIn("minutes old", years_ago.stderr)
        for bad in ("not-a-stamp", "2026-12-06"):
            with self.subTest(scan_id=bad):
                res = self.apply_with_scan_id(bad)
                self.assertEqual(3, res.returncode, res.stdout + res.stderr)
                self.assertIn("cannot be checked", res.stderr)


@unittest.skipUnless(BASH and GIT, "requires bash and git")
class CleanEmptyRepoScanTests(DomainRootCase):
    """A repo with no commit yet made `rev-parse --abbrev-ref HEAD` print "HEAD" and fail, so the
    current branch became two lines and the scan emitted a broken co: record."""

    def test_a_repo_without_commits_adds_no_broken_record(self) -> None:
        empty = self.ws / "apps" / "Empty"
        empty.mkdir(parents=True)
        git(empty, "init", "--quiet")
        scan = self.scan()
        self.assertEqual(0, scan.returncode, scan.stdout + scan.stderr)
        for line in scan.stdout.splitlines():
            if line.startswith("@@ITEM\t"):
                with self.subTest(item=line.split("\t")[1]):
                    self.assertEqual(len(ITEM_FIELDS) + 1, len(line.split("\t")), line)
        self.assertEqual([], [i for i in parse_items(scan.stdout) if i.startswith("co:Empty")])


class CleanScriptShellPortabilityTests(unittest.TestCase):
    """bash 3.2 (macOS) has no mapfile, and under `set -u` bash < 4.4 aborts on an empty
    "${array[@]}" -- newer bash cannot show the difference, so check the script text."""

    def code_lines(self) -> list[tuple[int, str]]:
        return [(i + 1, ln) for i, ln in enumerate(CLEAN_SCRIPT.read_text(encoding="utf-8").splitlines())
                if not ln.lstrip().startswith("#")]

    def test_no_mapfile_or_readarray(self) -> None:
        for number, line in self.code_lines():
            with self.subTest(line=number):
                self.assertNotRegex(line, r"\b(mapfile|readarray)\b")

    def test_no_gnu_only_date_parsing(self) -> None:
        # `date -d STAMP` is GNU-only; on BSD/macOS it errored and the age check was skipped
        for number, line in self.code_lines():
            with self.subTest(line=number):
                self.assertNotRegex(line, r"\bdate\s+(-[a-zA-Z]+\s+)*-d\b")

    def test_every_expansion_of_the_repo_list_is_behind_a_length_guard(self) -> None:
        lines = CLEAN_SCRIPT.read_text(encoding="utf-8").splitlines()
        hits = [i for i, ln in enumerate(lines)
                if '"${repo_paths[@]}"' in ln and not ln.lstrip().startswith("#")]
        self.assertTrue(hits)
        for i in hits:
            window = "\n".join(lines[max(0, i - 8): i + 1])
            self.assertIn('"${#repo_paths[@]}" -gt 0', window, f"unguarded expansion at line {i + 1}")


# ---------------------------------------------------------------------------
# sync-workspace.sh
# ---------------------------------------------------------------------------

class SyncFixture(ToolEnv):
    """A root with a platform/.github clone holding a canonical workspace/ and an identical
    generated copy at the root."""

    def build_sync(self, marker: bool = True) -> None:
        self.ws = self.base / "ws"
        self.ws.mkdir()
        if marker:
            write(self.ws / ".an-workspace-root", "")
        self.gh = init_github_clone(self.ws / "platform" / ".github")
        (self.gh / "scripts").mkdir()
        shutil.copy(SYNC_SCRIPT, self.gh / "scripts" / "sync-workspace.sh")
        self.script = self.gh / "scripts" / "sync-workspace.sh"
        self.canon = self.gh / "workspace"
        write(self.canon / "CLAUDE.md", "# org\n")
        write(self.canon / ".claude" / "agents" / "alpha.md", "alpha\n")
        write(self.canon / ".claude" / "agents" / "beta.md", "beta\n")
        write(self.canon / ".claude" / "commands" / "run.md", "run\n")
        write(self.canon / ".claude" / "settings.json", "{}\n")
        write(self.canon / "README.md", "docs, never copied\n")
        shutil.copytree(self.canon, self.ws, dirs_exist_ok=True)
        (self.ws / "README.md").unlink()
        # sentinel clones for the validator's "full workspace" check
        (self.ws / "apps" / "MediaRefinery" / ".git").mkdir(parents=True)
        (self.ws / "Uploadarr" / ".git").mkdir(parents=True)

    def sync(self, *args: str) -> subprocess.CompletedProcess[str]:
        return self.bash(self.script, *args, cwd=self.gh)

    def backups(self) -> list[Path]:
        root = self.canon / ".backups"
        return sorted(root.iterdir()) if root.is_dir() else []


@unittest.skipUnless(BASH and GIT, "requires bash and git")
class SyncWorkspaceDomainTests(SyncFixture, unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self._links: list[Path] = []
        self.build_sync()

    def tearDown(self) -> None:
        for link in self._links:   # the link itself, before the temp tree is walked
            remove_dir_link(link)
        self._tmp.cleanup()

    def test_in_sync_root_found_by_marker_above_the_clone(self) -> None:
        res = self.sync("--check")
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertIn("in sync", res.stdout)

    def test_marker_finds_the_root_from_a_worktree_under_worktrees_dir(self) -> None:
        wt = self.ws / "_worktrees" / "dotgithub-x"
        (wt / "scripts").mkdir(parents=True)
        shutil.copy(SYNC_SCRIPT, wt / "scripts" / "sync-workspace.sh")
        shutil.copytree(self.canon, wt / "workspace")
        script = wt / "scripts" / "sync-workspace.sh"
        res = self.bash(script, "--check", cwd=wt)
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertIn("in sync", res.stdout)
        (self.ws / ".an-workspace-root").unlink()   # no marker: _worktrees/ is not a root
        res = self.bash(script, "--check", cwd=wt)
        self.assertEqual(1, res.returncode, res.stdout + res.stderr)
        self.assertIn("domain folder", res.stderr)

    def test_root_found_without_marker_through_the_domain_folder(self) -> None:
        (self.ws / ".an-workspace-root").unlink()
        res = self.sync("--check")
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertIn("in sync", res.stdout)

    def test_flat_clone_without_marker_still_falls_back_to_its_parent(self) -> None:
        flat = self.base / "flat"
        flat.mkdir()
        gh = init_github_clone(flat / ".github")
        (gh / "scripts").mkdir()
        shutil.copy(SYNC_SCRIPT, gh / "scripts" / "sync-workspace.sh")
        write(gh / "workspace" / "CLAUDE.md", "# org\n")
        write(flat / "CLAUDE.md", "# org\n")
        res = self.bash(gh / "scripts" / "sync-workspace.sh", "--check", cwd=gh)
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)

    def test_root_without_the_org_github_clone_is_refused(self) -> None:
        git(self.gh, "remote", "set-url", "origin", "https://github.com/someoneelse/.github.git")
        res = self.sync("--check")
        self.assertEqual(1, res.returncode, res.stdout + res.stderr)
        self.assertIn("does not look like", res.stderr)

    def test_stray_marker_inside_platform_cannot_make_the_platform_desk_the_root(self) -> None:
        write(self.ws / "platform" / "CLAUDE.md", "# platform desk\n")
        write(self.ws / "platform" / ".an-workspace-root", "")
        res = self.sync("--force")   # the clone is platform/.github: the nearest marker is platform/
        self.assertEqual(1, res.returncode, res.stdout + res.stderr)
        self.assertIn("domain folder", res.stderr)
        self.assertEqual("# platform desk\n", (self.ws / "platform" / "CLAUDE.md").read_text())
        self.assertFalse((self.ws / "platform" / ".claude").exists())
        self.assertEqual([], self.backups())

    def test_stray_marker_inside_platform_is_refused_even_without_the_real_marker(self) -> None:
        write(self.ws / "platform" / "CLAUDE.md", "# platform desk\n")
        write(self.ws / "platform" / ".an-workspace-root", "")
        (self.ws / ".an-workspace-root").unlink()
        res = self.sync("--force")
        self.assertEqual(1, res.returncode, res.stdout + res.stderr)
        self.assertEqual("# platform desk\n", (self.ws / "platform" / "CLAUDE.md").read_text())
        self.assertEqual([], self.backups())

    def test_a_folder_whose_parent_holds_the_marker_is_refused(self) -> None:
        inner = init_github_clone(self.ws / "other" / ".github")
        (inner / "scripts").mkdir()
        shutil.copy(SYNC_SCRIPT, inner / "scripts" / "sync-workspace.sh")
        write(inner / "workspace" / "CLAUDE.md", "# org\n")
        write(self.ws / "other" / ".an-workspace-root", "")
        res = self.bash(inner / "scripts" / "sync-workspace.sh", "--force", cwd=inner)
        self.assertEqual(1, res.returncode, res.stdout + res.stderr)
        self.assertIn("its parent holds", res.stderr)
        self.assertFalse((self.ws / "other" / "CLAUDE.md").exists())

    def test_empty_domain_list_is_never_expanded_bare(self) -> None:
        # bash < 4.4 under `set -u` aborts on "${empty[@]}"; every expansion of the (often empty)
        # domain list must sit behind a length guard. Newer bash cannot show the difference, so
        # check the script text, and run the no-domain path once for the behaviour.
        lines = SYNC_SCRIPT.read_text().splitlines()
        hits = [i for i, ln in enumerate(lines) if '"${ACTIVE_DOMAINS[@]}"' in ln]
        self.assertTrue(hits)
        for i in hits:
            window = "\n".join(lines[max(0, i - 1): i + 1])
            self.assertIn("${#ACTIVE_DOMAINS[@]}", window, f"unguarded expansion at line {i + 1}: {lines[i].strip()}")
        self.assertFalse((self.canon / "domains").exists())
        self.assertEqual(0, self.sync("--force").returncode)

    def test_check_reports_a_stale_agent_and_changes_nothing(self) -> None:
        stale = write(self.ws / ".claude" / "agents" / "gamma.md", "gone from canonical\n")
        res = self.sync("--check")
        self.assertEqual(1, res.returncode, res.stdout + res.stderr)
        self.assertIn("Stale", res.stdout)
        self.assertIn(".claude/agents/gamma.md", res.stdout)
        self.assertTrue(stale.exists())
        self.assertEqual([], self.backups())

    def test_plain_copy_refuses_to_delete_without_force(self) -> None:
        stale = write(self.ws / ".claude" / "agents" / "gamma.md")
        res = self.sync()
        self.assertEqual(1, res.returncode, res.stdout + res.stderr)
        self.assertIn("Refusing", res.stderr)
        self.assertTrue(stale.exists())
        self.assertEqual([], self.backups())

    def test_force_removes_the_stale_agent_after_a_backup(self) -> None:
        stale = write(self.ws / ".claude" / "agents" / "gamma.md", "precious\n")
        res = self.sync("--force")
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertFalse(stale.exists())
        self.assertIn("Deleted 1 stale", res.stdout)
        backups = self.backups()
        self.assertEqual(1, len(backups))
        self.assertEqual("precious\n", (backups[0] / ".claude" / "agents" / "gamma.md").read_text())
        self.assertTrue((self.ws / ".claude" / "agents" / "alpha.md").is_file())
        self.assertEqual(0, self.sync("--check").returncode)

    def test_force_deletes_nothing_outside_the_managed_subtrees(self) -> None:
        write(self.ws / ".claude" / "agents" / "gamma.md")   # the one stale file
        keep = [
            write(self.ws / ".claude" / "settings.local.json", "{}\n"),
            write(self.ws / ".claude" / "worktrees" / "wt-a" / "file.txt"),
            write(self.ws / ".claude" / "projects" / "p.txt"),
            write(self.ws / ".claude" / "agents" / "README.md"),
            write(self.ws / "CLAUDE.local.md"),
            write(self.ws / "notes.txt"),
            write(self.ws / "apps" / "MediaRefinery" / "src.txt"),
        ]
        res = self.sync("--force")
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        for path in keep:
            with self.subTest(path=path.relative_to(self.ws).as_posix()):
                self.assertTrue(path.exists())
        self.assertFalse((self.ws / ".claude" / "agents" / "gamma.md").exists())

    def test_stale_file_in_another_canonical_subdir_goes_and_its_empty_dir_with_it(self) -> None:
        write(self.canon / ".claude" / "skills" / "keep" / "SKILL.md", "keep\n")
        write(self.ws / ".claude" / "skills" / "keep" / "SKILL.md", "keep\n")
        write(self.ws / ".claude" / "skills" / "old" / "SKILL.md", "old\n")
        res = self.sync("--force")
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertFalse((self.ws / ".claude" / "skills" / "old").exists())
        self.assertTrue((self.ws / ".claude" / "skills" / "keep" / "SKILL.md").is_file())
        self.assertTrue((self.ws / ".claude" / "agents").is_dir())

    def test_drifted_file_is_still_refused_then_overwritten_with_force(self) -> None:
        write(self.ws / ".claude" / "agents" / "alpha.md", "hand edit\n")
        self.assertEqual(1, self.sync().returncode)
        self.assertEqual("hand edit\n", (self.ws / ".claude" / "agents" / "alpha.md").read_text())
        self.assertEqual(0, self.sync("--force").returncode)
        self.assertEqual("alpha\n", (self.ws / ".claude" / "agents" / "alpha.md").read_text())
        self.assertEqual(1, len(self.backups()))

    def test_domains_dir_is_not_copied_to_the_root(self) -> None:
        write(self.canon / "domains" / "cognitivesystems" / "CLAUDE.md", "# cs desk\n")
        res = self.sync("--check")
        self.assertNotIn("domains/", res.stdout)
        self.sync("--force")
        self.assertFalse((self.ws / "domains").exists())
        self.assertFalse((self.ws / ".claude" / "domains").exists())
        self.assertEqual("# org\n", (self.ws / "CLAUDE.md").read_text())

    def test_domain_desk_renders_only_into_an_existing_folder(self) -> None:
        write(self.canon / "domains" / "cognitivesystems" / "CLAUDE.md", "# cs desk\n")
        write(self.canon / "domains" / "cognitivesystems" / ".claude" / "agents" / "desk.md", "desk\n")
        write(self.canon / "domains" / "catalog" / "CLAUDE.md", "# catalog desk\n")
        write(self.canon / "domains" / "apps" / "CLAUDE.md", "# apps desk\n")
        (self.ws / "cognitivesystems").mkdir()
        (self.ws / "apps" / ".git").mkdir()   # a clone that merely shares a domain name
        res = self.sync("--check")
        self.assertEqual(1, res.returncode, res.stdout + res.stderr)
        self.assertIn("cognitivesystems/CLAUDE.md", res.stdout)
        self.assertIn("not rendered", res.stdout)
        res = self.sync()   # missing files only: no force needed
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertEqual("# cs desk\n", (self.ws / "cognitivesystems" / "CLAUDE.md").read_text())
        self.assertTrue((self.ws / "cognitivesystems" / ".claude" / "agents" / "desk.md").is_file())
        self.assertFalse((self.ws / "catalog").exists())
        self.assertFalse((self.ws / "apps" / "CLAUDE.md").exists())
        self.assertEqual("# org\n", (self.ws / "CLAUDE.md").read_text())
        self.assertEqual(0, self.sync("--check").returncode)

    def test_stale_agent_in_a_domain_desk_is_removed_with_a_backup(self) -> None:
        write(self.canon / "domains" / "cognitivesystems" / "CLAUDE.md", "# cs desk\n")
        write(self.canon / "domains" / "cognitivesystems" / ".claude" / "agents" / "desk.md", "desk\n")
        (self.ws / "cognitivesystems").mkdir()
        self.assertEqual(0, self.sync().returncode)
        old = write(self.ws / "cognitivesystems" / ".claude" / "agents" / "old.md", "old desk agent\n")
        keep = write(self.ws / "cognitivesystems" / "notes.txt")
        res = self.sync("--check")
        self.assertEqual(1, res.returncode, res.stdout + res.stderr)
        self.assertIn("cognitivesystems/.claude/agents/old.md", res.stdout)
        res = self.sync("--force")
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertFalse(old.exists())
        self.assertTrue(keep.exists())
        self.assertTrue((self.ws / "cognitivesystems" / ".claude" / "agents" / "desk.md").is_file())
        backups = self.backups()
        self.assertEqual(
            "old desk agent\n",
            (backups[-1] / "cognitivesystems" / ".claude" / "agents" / "old.md").read_text(),
        )

    def test_the_home_directory_is_refused_as_the_root(self) -> None:
        drifted = write(self.ws / "CLAUDE.md", "hand edit\n")
        stale = write(self.ws / ".claude" / "agents" / "gamma.md")
        env = tool_env(self.base, self.ws)   # HOME is the workspace root itself
        for mode in ("--check", "--force"):
            with self.subTest(mode=mode):
                res = run_bash(env, self.script, mode, cwd=self.gh)
                self.assertEqual(1, res.returncode, res.stdout + res.stderr)
                self.assertIn("refusing to operate on", res.stderr)
        self.assertEqual("hand edit\n", drifted.read_text())
        self.assertTrue(stale.exists())
        self.assertEqual([], self.backups())

    def assert_link_refused(self, link: Path) -> None:
        """Turn LINK (a folder of the fixture root) into a link to a copy of itself elsewhere,
        then prove --check and --force both refuse and neither the root nor the target changes."""
        write(self.ws / "CLAUDE.md", "hand edit\n")                       # --force would overwrite this
        write(self.ws / ".claude" / "agents" / "gamma.md", "stale\n")     # ... and delete this
        outside = self.base / "outside" / "target"
        shutil.copytree(link, outside)
        shutil.rmtree(link)   # the fixture's own folder, in this test's temp tree
        if not make_dir_link(link, outside):
            self.skipTest("cannot create a directory link on this platform")
        self._links.append(link)
        snapshot = {p: p.read_bytes() for p in outside.rglob("*") if p.is_file()}
        for mode in ("--check", "--force"):
            with self.subTest(mode=mode):
                res = self.sync(mode)
                self.assertEqual(1, res.returncode, res.stdout + res.stderr)
                self.assertIn("symlinks or junctions", res.stderr)
                self.assertIn(link.relative_to(self.ws).as_posix(), res.stderr)
        self.assertEqual("hand edit\n", (self.ws / "CLAUDE.md").read_text())
        self.assertEqual([], self.backups())
        self.assertEqual(snapshot, {p: p.read_bytes() for p in outside.rglob("*") if p.is_file()})

    def test_a_linked_root_dot_claude_is_refused(self) -> None:
        self.assert_link_refused(self.ws / ".claude")

    def test_a_linked_managed_subtree_is_refused(self) -> None:
        self.assert_link_refused(self.ws / ".claude" / "agents")

    def test_a_linked_domain_folder_is_refused_even_with_no_desk_to_render(self) -> None:
        self.assertFalse((self.canon / "domains").exists())
        self.assert_link_refused(self.ws / "apps")


# ---------------------------------------------------------------------------
# validate-governance.py
# ---------------------------------------------------------------------------

class ValidatorLayoutTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self._tmp.name) / "ws"
        self.ws.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_resolve_repo_flat_domain_and_missing(self) -> None:
        (self.ws / "MediaRefinery").mkdir()
        (self.ws / "apps" / "Uploadarr").mkdir(parents=True)
        (self.ws / "cognitivesystems" / "Proxmox_Systems").mkdir(parents=True)
        self.assertEqual(self.ws / "MediaRefinery", VALIDATOR.resolve_repo(self.ws, "MediaRefinery"))
        self.assertEqual(self.ws / "apps" / "Uploadarr", VALIDATOR.resolve_repo(self.ws, "Uploadarr"))
        self.assertEqual(
            self.ws / "cognitivesystems" / "Proxmox_Systems",
            VALIDATOR.resolve_repo(self.ws, "Proxmox_Systems"),
        )
        self.assertIsNone(VALIDATOR.resolve_repo(self.ws, "Memberarr"))

    def test_resolve_repo_prefers_the_domain_path_when_both_are_clones(self) -> None:
        # the same order clean-workspace.sh uses for a flat twin of a domain repo
        (self.ws / "Uploadarr" / ".git").mkdir(parents=True)
        (self.ws / "apps" / "Uploadarr" / ".git").mkdir(parents=True)
        self.assertEqual(self.ws / "apps" / "Uploadarr", VALIDATOR.resolve_repo(self.ws, "Uploadarr"))
        shutil.rmtree(self.ws / "apps")
        self.assertEqual(self.ws / "Uploadarr", VALIDATOR.resolve_repo(self.ws, "Uploadarr"))

    def test_workspace_root_problem_refuses_domain_folders_and_folders_inside_the_root(self) -> None:
        (self.ws / "platform").mkdir()
        (self.ws / "other").mkdir()
        self.assertIsNone(VALIDATOR.workspace_root_problem(self.ws))
        for name in (*DOMAINS, "_worktrees", "Platform", "APPS"):
            with self.subTest(name=name):
                self.assertIn("domain folder", VALIDATOR.workspace_root_problem(self.ws / name))
        write(self.ws / ".an-workspace-root", "")
        self.assertIsNone(VALIDATOR.workspace_root_problem(self.ws))
        self.assertIn("sits inside the workspace root", VALIDATOR.workspace_root_problem(self.ws / "other"))

    def test_a_stray_marker_in_platform_makes_the_default_root_refused(self) -> None:
        write(self.ws / ".an-workspace-root", "")
        write(self.ws / "platform" / ".an-workspace-root", "")
        with mock.patch.object(VALIDATOR, "REPO_ROOT", self.ws / "platform" / ".github"):
            root = VALIDATOR.default_workspace_root()
        self.assertEqual(self.ws / "platform", root)
        self.assertIsNotNone(VALIDATOR.workspace_root_problem(root))

    def test_main_exits_2_for_a_domain_folder_root(self) -> None:
        (self.ws / "platform").mkdir()
        argv = ["validate-governance.py", "--workspace-root", str(self.ws / "platform")]
        err = io.StringIO()
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stderr(err):
            code = VALIDATOR.main()
        self.assertEqual(2, code)
        self.assertIn("domain folder", err.getvalue())

    def test_resolve_repo_prefers_the_real_clone_over_a_leftover_folder(self) -> None:
        (self.ws / "Uploadarr").mkdir()   # empty leftover at the old flat path
        (self.ws / "apps" / "Uploadarr" / ".git").mkdir(parents=True)
        self.assertEqual(self.ws / "apps" / "Uploadarr", VALIDATOR.resolve_repo(self.ws, "Uploadarr"))

    def test_default_workspace_root_uses_the_marker_then_the_flat_parent(self) -> None:
        write(self.ws / ".an-workspace-root", "")
        with mock.patch.object(VALIDATOR, "REPO_ROOT", self.ws / "platform" / ".github"):
            self.assertEqual(self.ws, VALIDATOR.default_workspace_root())
        with mock.patch.object(VALIDATOR, "REPO_ROOT", self.ws / "_worktrees" / "dotgithub-x"):
            self.assertEqual(self.ws, VALIDATOR.default_workspace_root())
        (self.ws / ".an-workspace-root").unlink()
        with mock.patch.object(VALIDATOR, "REPO_ROOT", self.ws / ".github"):
            self.assertEqual(self.ws, VALIDATOR.default_workspace_root())
        with mock.patch.object(VALIDATOR, "REPO_ROOT", self.ws / "platform" / ".github"):
            self.assertEqual(self.ws, VALIDATOR.default_workspace_root())

    def test_sibling_checks_find_a_clone_in_a_domain_folder(self) -> None:
        agents = self.ws / "apps" / "Uploadarr" / ".claude" / "agents"
        write(agents / "architect.md", "---\nname: architect\n---\n")
        report = VALIDATOR.Report()
        repos = {"Uploadarr": {"team_policy": "full-core", "domain_agents": []}}
        VALIDATOR.check_sibling_repo_teams(repos, {"architect": {}, "reviewer": {}}, self.ws, report)
        messages = [m for _, _, m in report.findings]
        self.assertFalse(any("sibling clone not found" in m for m in messages), messages)
        self.assertTrue(any("missing core role file(s) ['reviewer']" in m for m in messages), messages)


@unittest.skipUnless(BASH and GIT, "requires bash and git")
class ValidatorSyncDriftParityTests(SyncFixture, unittest.TestCase):
    """check_workspace_sync_drift must agree with sync-workspace.sh --check on the same root."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.build_sync()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def drift_findings(self) -> list[str]:
        report = VALIDATOR.Report()
        with mock.patch.object(VALIDATOR, "REPO_ROOT", self.gh):
            VALIDATOR.check_workspace_sync_drift(self.ws, report)
        return [m for level, area, m in report.findings if area == "workspace-sync"]

    def test_in_sync_has_no_findings_with_sentinels_at_flat_and_domain_paths(self) -> None:
        self.assertEqual([], self.drift_findings())
        self.assertEqual(0, self.sync("--check").returncode)

    def test_no_sentinels_is_the_isolated_clone_warning(self) -> None:
        shutil.rmtree(self.ws / "apps")
        findings = self.drift_findings()
        self.assertEqual(1, len(findings))
        self.assertIn("no full org workspace checkout", findings[0])

    def test_stale_and_domain_desk_findings_match_the_sync_script(self) -> None:
        write(self.canon / "domains" / "cognitivesystems" / "CLAUDE.md", "# cs desk\n")
        write(self.canon / "domains" / "catalog" / "CLAUDE.md", "# catalog desk\n")
        (self.ws / "cognitivesystems").mkdir()
        write(self.ws / ".claude" / "agents" / "gamma.md")
        script = self.sync("--check")
        self.assertEqual(1, script.returncode, script.stdout)
        findings = " ".join(self.drift_findings())
        self.assertIn("stale", findings)
        self.assertIn(".claude/agents/gamma.md", findings)
        self.assertIn("cognitivesystems/CLAUDE.md", findings)
        self.assertNotIn("catalog", findings)   # no folder at the root: skipped, not drift
        self.assertNotIn("domains/", findings)
        # after the script refreshes the root, the validator agrees it is in sync
        self.assertEqual(0, self.sync("--force").returncode)
        self.assertEqual([], self.drift_findings())


if __name__ == "__main__":
    unittest.main()
