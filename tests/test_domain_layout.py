"""Domain-layout coverage for the workspace tooling.

The AutomationNexus workspace root moves from flat clones (<root>/<repo>) to domain folders
(<root>/<domain>/<repo>, worktrees in <root>/_worktrees/, a root marker file
.an-workspace-root). During the transition both layouts coexist, one repo at a time, so
these fixtures build temp roots with fake git repos and prove that:

- clean-workspace.sh finds repos at the flat AND the domain path, never offers a domain
  folder, _worktrees/ or a desk's CLAUDE.md/.claude as an orphan, classifies worktrees in
  _worktrees/ like any other, and still refuses to remove anything protected;
- sync-workspace.sh finds the root by marker, removes a file the canonical source dropped
  (with a backup, gated behind --force), leaves every other local file alone, and renders a
  domain desk only into a folder that already exists;
- validate-governance.py resolves a repo at either path and checks sync drift with the same
  managed set as the sync script.

Everything runs in temp dirs; nothing here touches the real workspace.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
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
DOMAINS = ("platform", "cognitivesystems", "stackhull", "apps")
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
        git(repo, "worktree", "add", "--quiet", str(wt), branch)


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
    """Marker, root desk, and the four domain desks (CLAUDE.md + .claude/ each)."""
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


# ---------------------------------------------------------------------------
# clean-workspace.sh --apply on the domain layout (fresh fixture per test)
# ---------------------------------------------------------------------------

@unittest.skipUnless(BASH and GIT, "requires bash and git")
class CleanApplyDomainLayoutTests(unittest.TestCase, ToolEnv):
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
        self.build_sync()

    def tearDown(self) -> None:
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
        self.assertIn("does not look like", res.stderr)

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
        write(self.canon / "domains" / "stackhull" / "CLAUDE.md", "# sh desk\n")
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
        self.assertFalse((self.ws / "stackhull").exists())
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
        write(self.canon / "domains" / "stackhull" / "CLAUDE.md", "# sh desk\n")
        (self.ws / "cognitivesystems").mkdir()
        write(self.ws / ".claude" / "agents" / "gamma.md")
        script = self.sync("--check")
        self.assertEqual(1, script.returncode, script.stdout)
        findings = " ".join(self.drift_findings())
        self.assertIn("stale", findings)
        self.assertIn(".claude/agents/gamma.md", findings)
        self.assertIn("cognitivesystems/CLAUDE.md", findings)
        self.assertNotIn("stackhull", findings)   # no folder at the root: skipped, not drift
        self.assertNotIn("domains/", findings)
        # after the script refreshes the root, the validator agrees it is in sync
        self.assertEqual(0, self.sync("--force").returncode)
        self.assertEqual([], self.drift_findings())


if __name__ == "__main__":
    unittest.main()
